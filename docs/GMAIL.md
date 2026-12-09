# Connect Gmail

DocClass watches a Gmail inbox and classifies every new attachment within about 30 seconds.

- **Read-only.** DocClass never sends, deletes, moves or labels mail.
- Each result shows the sender, subject and received time.
- Supported attachments: PDF, Word, Excel, PowerPoint, TXT, CSV. Other files are listed as unsupported. Inline images are skipped.

## 1. Create the Google sign-in (once, about 10 minutes)

Use the Google account that owns the mailbox (or your organization's Google Cloud).

1. Open [Google Cloud Console](https://console.cloud.google.com/) and create a project.
2. **APIs & Services → Library →** search **Gmail API → Enable**.
3. **Google Auth Platform → Branding:** app name `DocClass`, your support email. Save.
4. **Audience:**
   - Google Workspace: choose **Internal**.
   - Personal Gmail: choose **External**, then under **Test users** add the mailbox address.
5. **Clients → Create client →** type **Desktop app →** Create **→ Download JSON**.
6. Save the file as:

| OS | Path |
|---|---|
| Windows | `%APPDATA%\DocClass\gmail_client_secret.json` |
| Linux / macOS | `~/.config/DocClass/gmail_client_secret.json` |

Or set `GMAIL_CREDENTIALS_FILE` in `.env` to its location.

## 2. Connect

1. Open the dashboard → **Email**.
2. Click **Connect Gmail**.
3. Sign in as the mailbox account and click **Allow**.

The page shows **Connected**.

Command line alternative: `python -m docclass gmail connect`

## 3. Turn on automatic classification

1. On the **Email** page, choose the **Model**.
2. Switch on **Classify new email attachments automatically**.

New attachments appear in **Email attachments** within about 30 seconds. Click one to see why it got its level.

- The watcher runs while the dashboard runs, and switches back on when the dashboard restarts.
- To keep it running all the time, install the background task: see [DEPLOY.md](../DEPLOY.md#5-run-in-the-background-always-on).
- Command line alternative: `python -m docclass gmail watch`. Don't run it at the same time as the dashboard watcher.

## 4. Stop or disconnect

- **Stop:** switch it off on the **Email** page.
- **Disconnect:** **Email → Disconnect** (or `python -m docclass gmail disconnect`). This revokes the sign-in and deletes the saved token.

## Settings

In `config/settings.yaml` (`gmail:` section) or `.env`:

| Setting | Default | Meaning |
|---|---|---|
| `poll_seconds` / `GMAIL_POLL_SECONDS` | `30` | How often to check (minimum 10) |
| `label` | `INBOX` | Only mail with this label |
| `query` | `has:attachment` | Extra Gmail search terms |
| `download_dir` / `GMAIL_DOWNLOAD_DIR` | `mail_attachments` | Where attachments are saved |
| `keep_attachments` | `true` | `false` deletes each copy after classification |

## Good to know

- **The model sees every attachment.** With the Claude API, attachments from any sender are sent to Anthropic. Use a local model if that is not acceptable.
- **Personal Gmail with an External app in Testing status:** Google ends the sign-in after 7 days. Click **Connect Gmail** again, or publish the app in **Audience**. Google Workspace with **Internal** has no such limit.
- **Saved attachments** in `mail_attachments/` are sensitive. Restrict access, or set `keep_attachments: false`.
- **Other providers** (Outlook / Microsoft 365) are not built in yet. Only Gmail is supported.
