"""Package identity, consent reference, tool pin and copyable installation artifacts."""

import importlib.util
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "integrations/m365-copilot/rig-agent"
spec = importlib.util.spec_from_file_location("rig_agent_builder", KIT / "build.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

SETTINGS = {
    "app_id": "074d7e0e-50ca-4c27-8774-09cd3ec7645b",
    "mcp_url": "https://mcp.pilot.example/mcp",
    "oauth_reference_id": "test-registration",
    "website_url": "https://pilot.example/",
    "privacy_url": "https://pilot.example/privacy",
    "terms_url": "https://pilot.example/terms",
}


class RigAgentPackageTests(unittest.TestCase):
    def test_installed_app_resolves_one_read_only_action_and_vault_reference(self):
        with TemporaryDirectory() as path:
            artifact = Path(path) / "industry-iq.zip"
            builder.build(SETTINGS, artifact)
            first = artifact.read_bytes()
            builder.build(SETTINGS, artifact)
            self.assertEqual(first, artifact.read_bytes())
            with ZipFile(artifact) as package:
                self.assertEqual(
                    set(package.namelist()),
                    {
                        "manifest.json",
                        "declarativeAgent.json",
                        "plugin.json",
                        "color.png",
                        "outline.png",
                    },
                )
                app = json.loads(package.read("manifest.json"))
                self.assertEqual(app["id"], SETTINGS["app_id"])
                (agent_ref,) = app["copilotAgents"]["declarativeAgents"]
                agent = json.loads(package.read(agent_ref["file"]))
                self.assertNotIn("capabilities", agent)
                (action,) = agent["actions"]
                plugin = json.loads(package.read(action["file"]))
                (runtime,) = plugin["runtimes"]
                self.assertEqual(runtime["type"], "RemoteMCPServer")
                self.assertEqual(runtime["spec"]["url"], SETTINGS["mcp_url"])
                self.assertEqual(
                    runtime["auth"],
                    {"type": "OAuthPluginVault", "reference_id": SETTINGS["oauth_reference_id"]},
                )
                (tool,) = runtime["spec"]["mcp_tool_description"]["tools"]
                self.assertEqual(tool["name"], "cepio_get_rig_certificate_horizon")
                self.assertEqual(runtime["run_for_functions"], [tool["name"]])
                self.assertEqual(plugin["functions"], [{"name": tool["name"]}])
                self.assertTrue(tool["annotations"]["readOnlyHint"])
                schema = tool["inputSchema"]
                self.assertEqual(set(schema["properties"]), {"app_url", "rig"})
                self.assertEqual(set(schema["required"]), set(schema["properties"]))
                self.assertFalse(schema["additionalProperties"])
                for icon, size in [("color", 192), ("outline", 32)]:
                    data = package.read(app["icons"][icon])
                    self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                    self.assertEqual(struct.unpack(">II", data[16:24]), (size, size))

    def test_prompt_preserves_historical_link_and_distinguishes_failed_lookup(self):
        instructions = json.loads(builder.files(SETTINGS)["declarativeAgent.json"])["instructions"]
        for expected in (
            "source_read_at",
            "register business date from as_of",
            "historical for its stated snapshot date, keep its exact Studio link",
            "current coverage is unverified",
            "no authorized finding, give no certificate count or Studio link",
        ):
            self.assertIn(expected, instructions)

    def test_blank_configuration_and_unexpected_secret_field_cannot_build(self):
        with self.assertRaises(ValueError):
            builder.files(json.loads((KIT / "config.template.json").read_text()))
        with self.assertRaises(ValueError):
            builder.files({**SETTINGS, "client_secret": "unused"})
        for field, value in [
            ("app_id", "00000000-0000-0000-0000-000000000000"),
            ("oauth_reference_id", ""),
        ]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                builder.files({**SETTINGS, field: value})

    def test_only_canonical_https_mcp_target_can_replace_previous_package(self):
        with TemporaryDirectory() as path:
            artifact = Path(path) / "industry-iq.zip"
            builder.build(SETTINGS, artifact)
            previous = artifact.read_bytes()
            for url in (
                "http://host.example/mcp",
                "https://user:pass@host.example/mcp",
                "https://host.example/another",
                "https://host.example/mcp?token=x",
                "https://host.example:invalid/mcp",
            ):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    builder.build({**SETTINGS, "mcp_url": url}, artifact)
                self.assertEqual(previous, artifact.read_bytes())


if __name__ == "__main__":
    unittest.main()
