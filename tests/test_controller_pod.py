"""Exercise the optional controller profile through installation and Helm."""

import subprocess

from render import PACKAGES, render_request
from test_compositions import chart_objects
from test_installation import PACKAGE, InstallationSchemaTestCase, public_ca_pem, ready
from test_managed_otel import installation, one


class ControllerPodTests(InstallationSchemaTestCase):
    def test_controller_pod_profile(self):
        request = installation()
        controller = one(request["spec"]["components"], "ARCController")
        profile = controller["controllerPod"]
        profile["caConfigMapRef"] = {"name": "public-roots"}
        self.validate_request(request, True)
        for invalid in (
            {},
            {"profile": "unknown"},
            dict(profile, caConfigMapRef={}),
            dict(profile, caConfigMapRef={"name": "../bundle"}),
        ):
            with self.subTest(invalid=invalid):
                controller["controllerPod"] = invalid
                self.validate_request(request, False)
        del controller["controllerPod"]
        one(request["spec"]["components"], "ARCRunnerPool")["controllerPod"] = profile
        self.validate_request(request, False)

    def test_controller_deployment(self):
        for bundle in (None, "public-roots"):
            with self.subTest(bundle=bundle):
                request = installation()
                controller = one(request["spec"]["components"], "ARCController")
                if bundle:
                    controller["controllerPod"]["caConfigMapRef"] = {"name": bundle}
                values = controller["spec"]["values"]
                values["tolerations"] = [{"key": "dedicated", "operator": "Exists"}]
                _, initial = render_request(PACKAGE, request)
                _, resources = render_request(PACKAGE, request, observed=ready(initial))
                child = one(resources, "ARCController")
                self.assertNotIn("controllerPod", child["spec"])
                _, (release,) = render_request(PACKAGES / "arc", child, "controller")
                deployment = one(chart_objects(release), "Deployment")
                pod = deployment["spec"]["template"]["spec"]
                self.assertEqual(pod["tolerations"], values["tolerations"])
                self.assertEqual(
                    pod["serviceAccountName"], values["serviceAccount"]["name"]
                )
                self.assertEqual(
                    pod["securityContext"],
                    {
                        "runAsNonRoot": True,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                )
                manager = pod["containers"][0]
                self.assertEqual(manager["resources"], values["resources"])
                self.assertIn("--metrics-addr=:8080", manager["args"])
                self.assertEqual(
                    manager["securityContext"],
                    {
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                )
                env = {v["name"]: v.get("value") for v in manager.get("env", [])}
                if bundle:
                    self.assertEqual(
                        env["SSL_CERT_FILE"], "/etc/ca-bundle/ca-certificates.crt"
                    )
                    self.assertEqual(env["SSL_CERT_DIR"], "/etc/ca-bundle")
                    (mount,) = [
                        m
                        for m in manager["volumeMounts"]
                        if m["mountPath"] == env["SSL_CERT_DIR"]
                    ]
                    self.assertTrue(mount["readOnly"])
                    (volume,) = [
                        v for v in pod["volumes"] if v["name"] == mount["name"]
                    ]
                    self.assertEqual(volume["configMap"]["name"], bundle)
                else:
                    self.assertNotIn("SSL_CERT_FILE", env)
                    self.assertNotIn("SSL_CERT_DIR", env)
                    self.assertFalse(any("configMap" in v for v in pod["volumes"]))

    def test_namespace_trust_selects_the_distributed_bundle(self):
        request = installation()
        spec = request["spec"]
        controller = one(spec["components"], "ARCController")
        for ns in spec["namespaces"]:
            if ns["name"] == controller["namespace"]:
                ns["trustCA"] = True
        spec["caBundle"] = {
            "name": "public-roots",
            "namespace": "trust",
            "key": "roots",
        }
        source = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "public-roots", "namespace": "trust"},
            "data": {"roots": public_ca_pem()},
        }
        _, initial = render_request(PACKAGE, request, required=[source])
        bundle = one(initial, "ConfigMap")
        self.assertEqual(bundle["metadata"]["name"], "ca-certificates")
        self.assertEqual(bundle["metadata"]["namespace"], controller["namespace"])
        _, resources = render_request(
            PACKAGE, request, observed=ready(initial), required=[source]
        )
        values = one(resources, "ARCController")["spec"]["values"]
        self.assertEqual(
            values["volumes"][0]["configMap"]["name"], bundle["metadata"]["name"]
        )
        controller["controllerPod"]["caConfigMapRef"] = {"name": "other"}
        with self.assertRaises(subprocess.CalledProcessError) as error:
            render_request(PACKAGE, request, required=[source])
        self.assertIn("must name ca-certificates", error.exception.stderr)

    def test_conflicting_chart_values_fail(self):
        for key in (
            "securityContext",
            "podSecurityContext",
            "volumes",
            "volumeMounts",
            "env",
        ):
            with self.subTest(key=key):
                request = installation()
                controller = one(request["spec"]["components"], "ARCController")
                controller["controllerPod"]["caConfigMapRef"] = {"name": "public-roots"}
                controller["spec"]["values"][key] = (
                    {} if key.endswith("Context") else []
                )
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    render_request(PACKAGE, request)
                self.assertIn(
                    "controllerPod owns spec.values." + key, error.exception.stderr
                )
