# Deploy DocClass

## 1. Requirements

| | |
|---|---|
| OS | Windows 10/11 or Server, Linux, macOS |
| Software | Python 3.10+, Git |
| Model | **Local:** [Ollama](https://ollama.com) (a GPU with 8 GB+ is recommended) **or** **Cloud:** an Anthropic API key |

## 2. Install

```powershell
git clone <your-repository-url> docclass
cd docclass
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

Linux / macOS:

```bash
git clone <your-repository-url> docclass && cd docclass
./scripts/install.sh
```

The script creates `.venv`, installs the dependencies and creates `.env` from `.env.example`.

## 3. Choose the model

Edit `.env`.

**Local** (documents never leave the machine):

```powershell
ollama pull qwen3:8b
```

```ini
DOCCLASS_PROVIDER=qwen3
DOCCLASS_ALLOW_EXTERNAL_PROCESSING=false
```

**Claude API** (faster and more accurate; document text is sent to Anthropic):

```ini
DOCCLASS_PROVIDER=sonnet
DOCCLASS_ALLOW_EXTERNAL_PROCESSING=true
ANTHROPIC_API_KEY=<your key from console.anthropic.com>
```

Check the model:

```powershell
.venv\Scripts\python -m docclass providers --check
```

## 4. Start

```powershell
scripts\start.ps1
```

Linux / macOS: `./scripts/start.sh`

The dashboard opens at **http://127.0.0.1:8765**.

## 5. Run in the background (always on)

Needed if email attachments must be classified without anyone opening the dashboard.

**Windows** (starts when you sign in):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-startup-task.ps1
```

Remove it: `Unregister-ScheduledTask -TaskName DocClass -Confirm:$false`

**Linux** (systemd user service):

```bash
mkdir -p ~/.config/systemd/user
sed "s#/opt/docclass#$PWD#g" deploy/docclass.service > ~/.config/systemd/user/docclass.service
systemctl --user enable --now docclass
loginctl enable-linger "$USER"   # keep running after you sign out
```

## 6. Connect email (optional)

See [docs/GMAIL.md](docs/GMAIL.md).

## 7. Use it on a server

The dashboard only listens on `127.0.0.1` (by design). From your PC:

```bash
ssh -L 8765:127.0.0.1:8765 user@server
```

Then open http://127.0.0.1:8765. Remote Desktop to the server also works.

## 8. Configuration

| File | Purpose |
|---|---|
| `.env` | Model, API key, on/off switches. Never commit it. |
| `config/settings.yaml` | Providers, limits, reviewer, Gmail options |
| `config/classification_policy.yaml` | Levels, criteria, detectors. Replace with your organization's policy. |

## 9. Update

```powershell
git pull
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

Restart the dashboard (or the scheduled task / service).

## 10. Security checklist

- Keep `.env` and `%APPDATA%\DocClass\` private: they hold the API key and the Gmail sign-in.
- `output/` (reports) and `mail_attachments/` (saved attachments) contain sensitive data. Restrict access to these folders.
- External processing is off by default. Turning it on sends document text (secrets masked) to Anthropic.
- Do not expose port 8765 to the network.
- Original documents are only read, never changed.

## 11. Troubleshooting

| Problem | Fix |
|---|---|
| `python` not found | Install Python 3.10+ and tick "Add to PATH". |
| Model "not ready" | Local: start Ollama, run `ollama pull qwen3:8b`. Cloud: check `ANTHROPIC_API_KEY`. |
| `401` from Anthropic | The API key was revoked or mistyped. Create a new one. |
| Very slow local scans | The model does not fit in GPU memory. Use a GPU with 8 GB+, or the Claude API. |
| Port 8765 busy | The next free port is used; the start window prints the address. |
| Run the tests | `.venv\Scripts\python -m pytest` |
