"""Exercise cache provisioning with synthetic AWS observations and local Docker."""

import json
import unittest

import yaml
from render import PACKAGES, render_request

PACKAGE = PACKAGES / "eks-arc-cache"
EXAMPLE = yaml.safe_load((PACKAGE / "examples/cache.yaml.tmpl").read_text())
ACCOUNT = "0" * 12
KEY_ARN = f"arn:aws:kms:us-west-2:{ACCOUNT}:key/example"
ROLE_ARN = f"arn:aws:iam::{ACCOUNT}:role/{EXAMPLE['spec']['roleName']}"


def render(observed=(), *, manage_identity=False):
    request = {
        **EXAMPLE,
        "spec": {**EXAMPLE["spec"], "managePodIdentity": manage_identity},
    }
    composite, resources = render_request(PACKAGE, request, observed=observed)
    ready = next(
        c["status"] for c in composite["status"]["conditions"] if c["type"] == "Ready"
    )
    return ready, {r["kind"]: r for r in resources}


def mark_ready(resources):
    for kind, obj in resources.items():
        obj["status"] = {
            "conditions": [
                {
                    "type": "Ready",
                    "status": "True",
                    "reason": "Available",
                    "lastTransitionTime": "2026-01-01T00:00:00Z",
                }
            ]
        }
        if kind in ("Key", "Role"):
            obj["status"]["atProvider"] = {
                "arn": KEY_ARN if kind == "Key" else ROLE_ARN
            }
    return list(resources.values())


class CacheStorageTests(unittest.TestCase):
    def test_storage_precedes_access_and_identity(self):
        ready, storage = render()
        self.assertEqual(ready, "False")
        self.assertCountEqual(storage, ["Bucket", "Key"])
        self.assertFalse(storage["Bucket"]["spec"]["forProvider"]["forceDestroy"])
        self.assertTrue(storage["Key"]["spec"]["forProvider"]["enableKeyRotation"])

        ready, protected = render(mark_ready(storage))
        self.assertEqual(ready, "False")
        self.assertNotIn("RolePolicy", protected)
        for name, obj in protected.items():
            if name != "Role":
                self.assertNotIn("Delete", obj["spec"]["managementPolicies"])
        encryption = protected["BucketServerSideEncryptionConfiguration"]["spec"][
            "forProvider"
        ]
        (rule,) = encryption["rule"]
        self.assertEqual(
            rule["applyServerSideEncryptionByDefault"],
            {"sseAlgorithm": "aws:kms", "kmsMasterKeyId": KEY_ARN},
        )
        self.assertTrue(rule["bucketKeyEnabled"])
        block = protected["BucketPublicAccessBlock"]["spec"]["forProvider"]
        for key in (
            "blockPublicAcls",
            "ignorePublicAcls",
            "blockPublicPolicy",
            "restrictPublicBuckets",
        ):
            self.assertTrue(block[key])
        bucket_policy = json.loads(
            protected["BucketPolicy"]["spec"]["forProvider"]["policy"]
        )
        tls = bucket_policy["Statement"][0]
        self.assertEqual(tls["Effect"], "Deny")
        self.assertEqual(tls["Condition"]["Bool"]["aws:SecureTransport"], "false")
        trust = json.loads(protected["Role"]["spec"]["forProvider"]["assumeRolePolicy"])
        conditions = trust["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            conditions["aws:RequestTag/kubernetes-namespace"],
            EXAMPLE["metadata"]["namespace"],
        )
        self.assertEqual(
            conditions["aws:RequestTag/kubernetes-service-account"],
            EXAMPLE["spec"]["serviceAccountName"],
        )
        self.assertEqual(
            conditions["aws:RequestTag/eks-cluster-arn"],
            f"arn:aws:eks:us-west-2:{ACCOUNT}:cluster/{EXAMPLE['spec']['clusterName']}",
        )

        ready, authorized = render(mark_ready(protected))
        self.assertEqual(ready, "False")
        self.assertNotIn("PodIdentityAssociation", authorized)
        policy = json.loads(authorized["RolePolicy"]["spec"]["forProvider"]["policy"])
        listing, objects, kms = policy["Statement"]
        self.assertEqual(
            listing["Condition"]["StringLike"]["s3:prefix"], "gh-actions-cache/*"
        )
        self.assertEqual(
            objects["Resource"],
            f"arn:aws:s3:::{EXAMPLE['spec']['bucket']}/gh-actions-cache/*",
        )
        self.assertEqual(kms["Resource"], KEY_ARN)
        self.assertEqual(
            kms["Condition"]["StringEquals"]["kms:ViaService"],
            "s3.us-west-2.amazonaws.com",
        )

        observations = mark_ready(authorized)
        ready, external = render(observations)
        self.assertEqual(ready, "True")
        self.assertNotIn("PodIdentityAssociation", external)
        ready, managed = render(observations, manage_identity=True)
        self.assertEqual(ready, "False")
        association = managed["PodIdentityAssociation"]["spec"]["forProvider"]
        self.assertEqual(association["roleArn"], ROLE_ARN)
        self.assertEqual(association["namespace"], EXAMPLE["metadata"]["namespace"])
        self.assertEqual(
            association["serviceAccount"], EXAMPLE["spec"]["serviceAccountName"]
        )

        observations = mark_ready(managed)
        ready, complete = render(observations, manage_identity=True)
        self.assertEqual(ready, "True")
        managed["BucketPolicy"]["status"]["conditions"][0]["status"] = "False"
        ready, degraded = render(observations, manage_identity=True)
        self.assertEqual(ready, "False")
        self.assertCountEqual(degraded, complete)


if __name__ == "__main__":
    unittest.main()
