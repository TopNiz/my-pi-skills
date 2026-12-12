---
name: google-drive
description: Access configured Google Drive accounts for any user. List and inspect files, download or export documents, create folders, upload files, replace ordinary file contents, rename or move items, and move explicitly confirmed items to Trash or restore them. Uses a skill-local OAuth client and separate authorization files for each configured account. Permanent deletion and emptying Trash are blocked.
compatibility: Python 3.10 or newer with the dependencies in pyproject.toml
---

# Google Drive

## Configuration and portability

Each installation supplies its own local configuration, workspace rules, and credentials. Never use an account merely because it appears in an example.

1. Copy `config.json` to `config.local.json` only when the local configuration does not already exist.
2. Add each permitted primary Google address under `accounts`. Use lowercase configuration keys.
3. Under each account, set `workspace_roots` to the project directories that select it. Use absolute paths or `~/` paths. Add `restrict_to_workspace_roots: true` to block the account outside those directories, even if it is named explicitly. Without this setting, the account can be named explicitly outside its mapped projects. An account with no roots is never selected automatically.
4. Store this skill's desktop Google OAuth client JSON at `accounts.drive/credentials.drive.json` and set `oauth_client_file` accordingly. The same Google OAuth app may serve Gmail and Drive, but keep a separate client JSON copy inside this skill folder. Never share another skill's account authorization files. An account entry can select a different client file stored inside this skill folder.
5. Keep `credentials_dir` set to `./accounts.drive`. Relative paths resolve against this skill directory. Each installation supplies and protects its own local files.
6. Install the dependencies with `uv sync` in this skill directory only with explicit user permission. Alternatively, set `python_runtime` in the local configuration to an existing virtual environment's Python executable with the required dependencies. The script does not install packages automatically.
7. Enable Google Drive API in the selected OAuth app's project. Ensure the selected account is allowed by the app's consent configuration.

Example local configuration:

```json
{
  "credentials_dir": "./accounts.drive",
  "oauth_client_file": "./accounts.drive/credentials.drive.json",
  "accounts": {
    "person@example.com": {
      "workspace_roots": ["~/projects/example"],
      "restrict_to_workspace_roots": true
    },
    "person@another-company.example": {
      "workspace_roots": ["~/projects/another-company"],
      "oauth_client_file": "./accounts.drive/second-client.json"
    }
  }
}
```

The example accounts are placeholders. Other people must supply their own account addresses and OAuth clients. Do not copy another user's client secrets or account credentials.

`config.local.json`, `accounts.drive/`, the local virtual environment, and credential filename patterns are excluded by this skill's `.gitignore`. Git ignores do not prevent Nextcloud, Google Drive, backup, or other synchronization. Warn the user before authorization if this skill folder is synchronized or shared. Do not silently relocate credentials outside the skill folder. Never commit or print credentials. On POSIX systems, newly created credential directories use mode `0700` and files use `0600`. On Windows, the user must also protect the location with account-specific filesystem permissions.

## Skill-local credential layout

Use the same storage strategy as the Gmail skill. A copy of the same OAuth client configuration is allowed, but this Drive skill keeps its own client file and separate Drive authorizations:

```text
accounts.drive/
  credentials.drive.json
  person@example.com/
    token.drive.json
  person@another-company.example/
    token.drive.json
```

Each Drive account receives its own separate authorization in `accounts.drive/<primary-address>/token.drive.json`. Existing Gmail and Calendar authorizations are not changed or overwritten. The requested permission is `https://www.googleapis.com/auth/drive`; this includes capabilities beyond the operations exposed by this skill. Permanent deletion is blocked by the skill, not by Google's scope.

## Authorization and account selection

Run the script from the actual project workspace. Resolve the script path against this skill directory. The script compares the real working directory to the configured project roots, resolving symlinks. A root matches only itself and its descendants. Do not change directories to bypass a restriction.

1. Run `resolve-account` without an account to see whether exactly one configured account matches the workspace. This check does not contact Google. Do not choose an account from the Drive folder name, a previous session, or a legacy `default_account` setting.
2. If there is no unique match and the user has not named an eligible account, ask which account to use. If the user names an account that conflicts with a workspace match, confirm the intended account before making a Drive request. Reject accounts restricted to other workspaces. Never try another account after a failed request without user approval.
3. Pass the selected account explicitly with `--account` before every Drive command, including status checks, dry runs, and writes. Verify the selected account with `status` before continuing. The script blocks an unknown or out-of-scope account rather than falling back.

Examples (run from the project directory):

```bash
python3 /path/to/skill/scripts/drive.py resolve-account
python3 /path/to/skill/scripts/drive.py --account "$ACCOUNT" status
python3 /path/to/skill/scripts/drive.py --account "$ACCOUNT" authorize
```

Use `authorize` only if a new authorization is needed and the user has approved it.

Authorization opens the system browser and waits up to five minutes for approval. It never prints the authorization URL, callback URL, codes, or credentials. Select the requested account and approve the Drive permission. The Drive API verifies the primary account before saving authorization and before each operation. An account mismatch stops the operation. A stored authorization is never silently replaced; replacement requires a separate, approved credential-management workflow.

The access credential refreshes in memory when needed. The initial refresh credential remains in its account's private local file. No credentials are printed during status checks. Suppress raw OAuth exceptions, HTTP error bodies, callback requests, and debug logging.

## Read operations

In these examples, `"$ACCOUNT"` is the primary address selected under the workspace rules above.

```bash
python3 scripts/drive.py --account "$ACCOUNT" list
python3 scripts/drive.py --account "$ACCOUNT" list --parent FOLDER_ID --limit 50
python3 scripts/drive.py --account "$ACCOUNT" list --parent FOLDER_ID --limit 1000
python3 scripts/drive.py --account "$ACCOUNT" list --trash
python3 scripts/drive.py --account "$ACCOUNT" info FILE_ID
python3 scripts/drive.py --account "$ACCOUNT" download FILE_ID --out /explicitly/approved/path
python3 scripts/drive.py --account "$ACCOUNT" export FILE_ID --mime application/pdf --out /explicitly/approved/path.pdf
```

Lists fetch pages internally, with a limit of 50 items by default and at most 1,000 per call. `has_more: true` means the output is incomplete. Do not describe such output as a complete folder listing. Pagination cursors remain in memory and are not printed. Ask before adding a larger or persistent listing workflow.

Downloads and exports require an explicit user request for the destination. They refuse to overwrite existing paths or create missing parent folders. A failed transfer can leave a partial newly created file; do not delete that file without user consent. Do not download files merely to check access. Follow workspace restrictions unless the user explicitly approves another location.

## Create and edit

All remote write commands default to a dry run. A dry run may read metadata, but does not modify Drive. Inspect the preview and obtain explicit user approval for the exact account, operation, and targets before executing it. A request to connect Drive is not permission to create or edit Drive files.

```bash
# Dry-run examples:
python3 scripts/drive.py --account "$ACCOUNT" mkdir "Folder name" --parent FOLDER_ID
python3 scripts/drive.py --account "$ACCOUNT" upload /approved/local/file.pdf --parent FOLDER_ID
python3 scripts/drive.py --account "$ACCOUNT" update FILE_ID /approved/local/replacement.pdf
python3 scripts/drive.py --account "$ACCOUNT" rename FILE_ID "New name"
python3 scripts/drive.py --account "$ACCOUNT" move FILE_ID --parent DESTINATION_FOLDER_ID

# After explicit user approval, add both flags:
# --execute --confirm-account <selected-primary-address>
# Existing-item operations also require: --confirm-id FILE_ID
```

Uploads and content replacements are limited to 50 MiB. A confirmed replacement overwrites the target's current contents. Never infer approval for a replacement from approval to upload a different file. Uploads create new files and do not replace matching names automatically. Folder creation can create a duplicate name; ask if the intended target is ambiguous. Inspect folder identity and ownership where needed.

The script supports ordinary file-content updates and Drive metadata changes. It does not edit the contents of native Google Docs, Sheets, or Slides. Those require their respective APIs or a separate, explicitly approved workflow. Native documents can be exported with the export command.

## Removal policy: Trash only

1. Treat requests to remove or delete as requests to move to Google Drive Trash.
2. Inspect the exact item ID, name, type, parents, current Trash state, and capabilities. Never select removal targets by broad patterns.
3. Explain folder effects: moving a folder to Trash also affects its contents.
4. Show the dry run and obtain explicit confirmation for the exact account and item before executing it.
5. Use only a metadata update with `trashed: true`. Verify the returned state.
6. If Trash fails, stop. Never fall back to permanent deletion or remove access permissions instead.
7. Restore only explicitly identified and approved items with `trashed: false`.

```bash
python3 scripts/drive.py --account "$ACCOUNT" trash FILE_ID
python3 scripts/drive.py --account "$ACCOUNT" trash FILE_ID --execute --confirm-account "$ACCOUNT" --confirm-id FILE_ID
python3 scripts/drive.py --account "$ACCOUNT" restore FILE_ID
python3 scripts/drive.py --account "$ACCOUNT" restore FILE_ID --execute --confirm-account "$ACCOUNT" --confirm-id FILE_ID
```

There is no permanent-delete command or empty-Trash command. The HTTP adapter rejects all DELETE requests. Do not bypass this adapter with another client. Google normally permanently deletes items after 30 days in Trash; moving to Trash is not indefinite retention. Shared-drive permissions and retention rules can differ.

## Scope discipline

Only touch items the user explicitly identified or that this agent created. Confirm ambiguous folder IDs, shared-drive boundaries, and effects on other users before writes. Do not create test folders or upload test files to verify access. Verify a connection with `status`, which reads only account metadata. This skill handles Drive, not Gmail operations. Never send email as part of this skill.
