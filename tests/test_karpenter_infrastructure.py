"""Validate Karpenter ownership boundaries and provider wiring with local renders."""

import json
import unittest

import yaml
from render import PACKAGES, render_request

PACKAGE = PACKAGES / "eks-karpenter-infrastructure"
LABEL = "arc.trogonstack.github.io/component"


def example():
    return yaml.safe_load((PACKAGE / "examples/infrastructure.yaml.tmpl").read_text())


def render(request, observed=()):
    xr, resources = render_request(PACKAGE, request, observed=observed)
    status = xr["status"]
    ready = next(c["status"] for c in status["conditions"] if c["type"] == "Ready")
    objects = {r["metadata"]["labels"][LABEL]: r for r in resources}
    return ready, status, objects


def statement_for(role, action):
    return next(
        s
        for policy in role["inlinePolicy"]
        for s in json.loads(policy["policy"])["Statement"]
        if action in (s["Action"] if isinstance(s["Action"], list) else [s["Action"]])
    )


class KarpenterInfrastructureTests(unittest.TestCase):
    def test_managed_roles_and_event_delivery(self):
        request = example()
        s = request["spec"]
        ready, status, objects = render(request)
        self.assertEqual(ready, "False")
        self.assertEqual(len(objects), 16)
        for obj in objects.values():
            self.assertEqual(obj["spec"]["providerConfigRef"], s["providerConfigRef"])
            self.assertEqual(
                obj["metadata"]["namespace"], request["metadata"]["namespace"]
            )
            if obj["kind"] != "Role":
                self.assertEqual(obj["spec"]["forProvider"]["region"], s["region"])

        params = {key: obj["spec"]["forProvider"] for key, obj in objects.items()}
        controller = params["controller"]
        trust = json.loads(controller["assumeRolePolicy"])["Statement"][0]
        self.assertEqual(trust["Principal"]["Service"], "pods.eks.amazonaws.com")
        self.assertEqual(
            trust["Condition"]["StringEquals"],
            {
                "aws:RequestTag/eks-cluster-arn": f"arn:aws:eks:{s['region']}:{s['accountId']}:cluster/{s['clusterName']}",
                "aws:RequestTag/kubernetes-namespace": s["controller"]["namespace"],
                "aws:RequestTag/kubernetes-service-account": s["controller"][
                    "serviceAccountName"
                ],
            },
        )
        node_arn = f"arn:aws:iam::{s['accountId']}:role/{s['node']['roleName']}"
        self.assertEqual(status["nodeRoleArn"], node_arn)
        self.assertEqual(
            statement_for(controller, "iam:PassRole")["Resource"], node_arn
        )
        delete = statement_for(controller, "ec2:TerminateInstances")
        self.assertIn(
            f"aws:ResourceTag/kubernetes.io/cluster/{s['clusterName']}",
            delete["Condition"]["StringEquals"],
        )
        self.assertEqual(
            params["node"]["managedPolicyArns"],
            [
                "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy",
                "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPullOnly",
            ],
        )
        association = params["pod-identity"]
        self.assertFalse(association["disableSessionTags"])
        self.assertEqual(association["namespace"], s["controller"]["namespace"])
        self.assertEqual(
            association["serviceAccount"], s["controller"]["serviceAccountName"]
        )
        self.assertEqual(params["node-access"]["type"], "EC2_LINUX")
        for selector, role in [
            (association["roleArnSelector"], "controller"),
            (params["node-access"]["principalArnFromRoleSelector"], "node"),
        ]:
            self.assertTrue(selector["matchControllerRef"])
            self.assertEqual(selector["matchLabels"], {LABEL: role})

        queue = params["queue"]
        self.assertEqual(queue["name"], s["interruptions"]["queueName"])
        self.assertTrue(queue["sqsManagedSseEnabled"])
        self.assertEqual(queue["messageRetentionSeconds"], 300)
        arn = f"arn:aws:sqs:{s['region']}:{s['accountId']}:{queue['name']}"
        self.assertEqual(
            statement_for(controller, "sqs:ReceiveMessage")["Resource"], arn
        )
        allow, deny = json.loads(params["queue-policy"]["policy"])["Statement"]
        self.assertEqual(allow["Principal"], {"Service": "events.amazonaws.com"})
        self.assertEqual(allow["Resource"], arn)
        self.assertEqual(deny["Condition"]["Bool"]["aws:SecureTransport"], "false")
        expected_rules = []
        for event in ("health", "spot", "rebalance", "state", "reservation"):
            key = f"rule-{event}"
            target = params[f"target-{event}"]
            self.assertEqual(target["arn"], arn)
            self.assertEqual(target["ruleSelector"]["matchLabels"], {LABEL: key})
            pattern = json.loads(params[key]["eventPattern"])
            self.assertEqual(
                pattern["source"], ["aws.health" if event == "health" else "aws.ec2"]
            )
            name = objects[key]["metadata"]["annotations"][
                "crossplane.io/external-name"
            ]
            expected_rules.append(
                f"arn:aws:events:{s['region']}:{s['accountId']}:rule/{name}"
            )
        self.assertCountEqual(
            allow["Condition"]["ArnEquals"]["aws:SourceArn"], expected_rules
        )

        for obj in objects.values():
            obj["status"] = {"conditions": [{"type": "Ready", "status": "True"}]}
        ready, _, _ = render(request, list(objects.values()))
        self.assertEqual(ready, "True")
        objects["queue"]["status"]["conditions"].append(
            {"type": "Synced", "status": "False"}
        )
        ready, _, kept = render(request, list(objects.values()))
        self.assertEqual(ready, "False")
        self.assertCountEqual(kept, objects)

    def test_associations_for_existing_roles_only(self):
        request = example()
        s = request["spec"]
        s["node"].pop("attachCniPolicy")
        s["node"]["mode"] = s["controller"]["mode"] = "Existing"
        s["interruptions"]["mode"] = "Existing"
        _, status, objects = render(request)
        self.assertCountEqual(objects, ["pod-identity", "node-access"])
        self.assertEqual(
            objects["pod-identity"]["spec"]["forProvider"]["roleArn"],
            status["controllerRoleArn"],
        )
        self.assertEqual(
            objects["node-access"]["spec"]["forProvider"]["principalArn"],
            status["nodeRoleArn"],
        )
        self.assertEqual(status["interruptionQueue"], s["interruptions"]["queueName"])

    def test_external_bindings_with_an_existing_queue(self):
        request = example()
        s = request["spec"]
        s["controller"]["managePodIdentity"] = False
        s["node"]["manageAccessEntry"] = False
        s["node"]["attachCniPolicy"] = True
        s["interruptions"]["mode"] = "Existing"
        _, _, objects = render(request)
        self.assertCountEqual(objects, ["controller", "node"])
        self.assertIn(
            "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",
            objects["node"]["spec"]["forProvider"]["managedPolicyArns"],
        )
        policy = statement_for(
            objects["controller"]["spec"]["forProvider"], "sqs:GetQueueUrl"
        )
        self.assertTrue(
            policy["Resource"].endswith(":" + s["interruptions"]["queueName"])
        )

    def test_no_queue_permissions_when_interruptions_disabled(self):
        request = example()
        s = request["spec"]
        s["interruptions"] = {"mode": "Disabled"}
        s["node"] = {
            "mode": "Existing",
            "roleName": "custom-node",
            "manageAccessEntry": False,
        }
        _, _, objects = render(request)
        self.assertCountEqual(objects, ["controller", "pod-identity"])
        self.assertNotIn("sqs:", json.dumps(objects))
        policy = statement_for(
            objects["controller"]["spec"]["forProvider"], "iam:PassRole"
        )
        self.assertTrue(policy["Resource"].endswith(":role/custom-node"))
