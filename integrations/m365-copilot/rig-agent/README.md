# Industry IQ in Microsoft 365 Copilot

This kit builds a private Industry IQ declarative agent. An operator pastes a registered application URL and asks which certificates for a named rig are due in the next 30 days. The retained assessment supplies the dates, separate due and overdue counts, and exact Studio link.

The package connects one pinned tool, `cepio_get_rig_certificate_horizon(app_url, rig)`, to the canonical CEPIO HTTPS `/mcp` endpoint. Copilot hosts the conversation. Industry IQ owns industrial assessment, access checks and evidence. The color and outline icons reuse the CEPIO Studio pilot's derrick artwork.

## Prepare the tenant

1. Confirm that the tenant permits private app upload for the pilot. The pilot user needs access to Microsoft 365 Copilot or an eligible Microsoft 365 Copilot Chat environment with the required configured billing and licensing.
2. Deploy the CEPIO host revision that serves the pinned tool. The operator app URL and rig alias must resolve to an approved source for the signed-in user. Sign in to Industry IQ Studio with the identity authorized to open the retained assessment.
3. Configure a delegated Entra OAuth client for the CEPIO API. Pin its verified client ID on the CEPIO host. Configure the pilot's API audience, actual delegated read scope, tenant, reader role, and existing source grant. Register Microsoft's callback `https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect` on the OAuth client. This is the redirect for this declarative-agent plugin flow.
4. In **Teams Developer Portal → Tools → OAuth client registration**, or Microsoft 365 Agents Toolkit, register the canonical CEPIO resource, tenant authorization and token endpoints, and delegated API scope. Keep PKCE enabled. Use **My organization only** for the pilot. Microsoft's current instructions require **Any Teams app** for this MCP action because an individual Teams app restriction can cause tool calls to return 404. Restrict the pilot users separately through publishing and CEPIO policy. Record the **OAuth client registration ID** issued by the portal. The vault reference, Entra client ID and Microsoft 365 app ID have different purposes. Place any confidential client credentials only in the Microsoft token-store setup.
5. Keep the app registration and publisher identity stable for upgrades. Use the publisher's applicable support, privacy and terms pages.

[Microsoft OAuth configuration](https://learn.microsoft.com/en-us/plugins/plugin-authentication-oauth) · [Microsoft declarative-agent MCP setup and user sign-in flow](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/build-mcp-plugins)

## Build and install

Copy `config.template.json` to a local file. Fill in the six public fields.

| Field | Value |
| --- | --- |
| `app_id` | Microsoft 365 app GUID for this private Industry IQ agent |
| `mcp_url` | Qualified CEPIO HTTPS endpoint ending in `/mcp` |
| `oauth_reference_id` | OAuth auth config ID from the Microsoft token store |
| `website_url`, `privacy_url`, `terms_url` | The publisher's HTTPS support, privacy and terms URLs |

From the kit directory, run the standard-library builder.

```sh
python build.py /path/to/config.json /path/to/Industry-IQ.zip
```

Upload the resulting ZIP as a custom app in the pilot tenant, or use the tenant's private app catalog for the pilot group. An eligible pilot user opens Microsoft 365 Copilot, selects **Agents**, adds or opens **Industry IQ**, and enters the request with the operator app link and rig. Microsoft handles delegated sign-in when needed. The app URL is a lookup key for an approved connection. A source owner grants customer data access separately.

## Accept in the target host

* Use a single prompt containing an authorized app URL and the registered rig. With an existing OAuth session, confirm that Copilot calls the pinned read tool and produces the complete dated result. Compare **the register date, native certificate ID, expiry date, due count, overdue count and Studio URL** to the stored assessment. Open the URL and verify the selected revision under the same user.
* Use a first-time user who has a source grant. Complete Copilot's sign-in dialog and confirm that the original request returns one answer without retyping. Check what the tenant displays when sign-in is cancelled.
* Use a user outside the grant, then an unregistered link. Confirm no rig details or Studio link is returned. Repeat a previously successful question after revocation in a fresh chat.
* Ask for today’s horizon while a historical snapshot is the latest readable revision. Confirm Copilot labels its `as_of` date, keeps its exact Studio link and states that current coverage is unverified. If `source_read_at` is available, it identifies retrieval time. A failed refresh can leave an earlier assessment readable. A failed lookup returns no finding or Studio link.
* Check a complete zero-due assessment and an unavailable source separately. Record whether Copilot preserved each result and did not infer dates or omit overdue certificates. Exercise a renewal and open the earlier link to verify its original evidence.

A validated archive verifies package structure. Only an observed Microsoft 365 session confirms installation, consent, original-question continuation, and faithful rendering in the target tenant. The conversational host can rewrite the response. Capture the actual tool invocation and compare what the user sees to the stored assessment. This package makes no model selection or MAI inference call.

The manifests use Microsoft 365 app schema 1.24, declarative agent 1.5 and MCP plugin 2.4. These schemas are available from [Microsoft's schema repository](https://github.com/microsoft/json-schemas/tree/c712c5386262bf5074d7c249c50b50d6a370e023). The package uses the [pinned MCP action format](https://learn.microsoft.com/en-us/plugins/plugin-dynamic-tool-discovery).
