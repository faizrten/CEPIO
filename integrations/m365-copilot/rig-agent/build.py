"""Build the private Industry IQ declarative agent with a tenant's public registration values."""

import argparse
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from uuid import UUID
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
TOOL = "cepio_get_rig_certificate_horizon"
FIELDS = {"app_id", "mcp_url", "oauth_reference_id", "website_url", "privacy_url", "terms_url"}


def https_url(value, *, mcp=False):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c in "<>\\" for c in value):
        raise ValueError("Enter an HTTPS URL.")
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
    ):
        raise ValueError("Enter an HTTPS URL without credentials.")
    if url.port == 0:
        raise ValueError("An HTTPS port must be greater than zero.")
    if mcp and (url.path != "/mcp" or "?" in value or "#" in value):
        raise ValueError("The agent requires the canonical /mcp URL.")
    return value


def files(config):
    if not isinstance(config, dict) or set(config) != FIELDS:
        raise ValueError("Provide exactly the public registration fields in config.template.json.")
    app_id = UUID(config["app_id"])
    if not app_id.int:
        raise ValueError("A registered Microsoft 365 app ID is required.")
    reference = config["oauth_reference_id"]
    if (
        not isinstance(reference, str)
        or not reference
        or any(c.isspace() or not c.isprintable() or c in "<>{}" for c in reference)
    ):
        raise ValueError("Enter the OAuth auth config ID issued by Microsoft.")
    url = https_url(config["mcp_url"], mcp=True)
    publisher = {
        "name": "CEPIO",
        "websiteUrl": https_url(config["website_url"]),
        "privacyUrl": https_url(config["privacy_url"]),
        "termsOfUseUrl": https_url(config["terms_url"]),
    }
    manifest = {
        "$schema": "https://developer.microsoft.com/json-schemas/teams/v1.24/MicrosoftTeams.schema.json",
        "manifestVersion": "1.24",
        "version": "1.0.0",
        "id": str(app_id),
        "developer": publisher,
        "name": {"short": "Industry IQ", "full": "CEPIO Industry IQ"},
        "description": {
            "short": "Review rig certificate findings and open their evidence in Studio.",
            "full": "Ask about a registered rig’s certificate expiry horizon and inspect the saved Industry IQ assessment in Studio.",
        },
        "icons": {"color": "color.png", "outline": "outline.png"},
        "accentColor": "#075C4B",
        "copilotAgents": {
            "declarativeAgents": [{"id": "industryIQ", "file": "declarativeAgent.json"}]
        },
    }
    tool = {
        "name": TOOL,
        "description": "Read the latest authorized, saved 30-day rig certificate finding for the supplied application and rig.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "app_url": {
                    "type": "string",
                    "description": "Operator application URL supplied by the user.",
                },
                "rig": {
                    "type": "string",
                    "description": "Rig ID or registered alias supplied by the user.",
                },
            },
            "required": ["app_url", "rig"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    }
    plugin = {
        "$schema": "https://developer.microsoft.com/json-schemas/copilot/plugin/v2.4/schema.json",
        "schema_version": "v2.4",
        "name_for_human": "Industry IQ",
        "namespace": "IndustryIQ",
        "description_for_human": "Read saved rig certificate assessments from Industry IQ.",
        "functions": [{"name": TOOL}],
        "runtimes": [
            {
                "type": "RemoteMCPServer",
                "auth": {"type": "OAuthPluginVault", "reference_id": reference},
                "spec": {"url": url, "mcp_tool_description": {"tools": [tool]}},
                "run_for_functions": [TOOL],
            }
        ],
    }
    return {
        "manifest.json": (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode(),
        "plugin.json": (json.dumps(plugin, ensure_ascii=False, indent=2) + "\n").encode(),
        **{
            name: (HERE / name).read_bytes()
            for name in ("declarativeAgent.json", "color.png", "outline.png")
        },
    }


def build(config, destination):
    payloads = files(config)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
        tmp = Path(temporary.name)
    try:
        with ZipFile(tmp, "w") as package:
            for name, payload in payloads.items():
                info = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                package.writestr(info, payload)
        os.replace(tmp, destination)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Public tenant registration fields")
    parser.add_argument("output", type=Path, help="Destination Microsoft 365 agent ZIP")
    args = parser.parse_args()
    try:
        build(json.loads(args.config.read_text(encoding="utf-8")), args.output)
    except (ValueError, TypeError, OSError, AttributeError) as error:
        parser.exit(2, f"Package build failed: {error}\n")
