# DocClass: document classification agent

DocClass reads documents and email attachments and classifies each as **Public**, **Internal**, **Confidential**, **Restricted** or **Classified**. Every result comes with its evidence, a confidence score, and a flag when a person should check it.

![Overview](docs/screenshots/overview.png)

## What it does

- Reads PDF, Word, Excel, PowerPoint, TXT and CSV, in English and Arabic.
- Combines rule-based detection (passwords, IDs, card numbers, markings) with an AI model.
- Quotes the evidence it relied on, and checks each quote exists in the document.
- Flags uncertain results for human review.
- Classifies new Gmail attachments automatically.
- Never changes, moves or deletes the original files.
- Runs with a local model (nothing leaves the machine) or the Claude API.

## Screenshots

| | |
|---|---|
| **New scan:** pick a folder and a model | ![New scan](docs/screenshots/scan.png) |
| **Results:** every document, its level and review status | ![Results](docs/screenshots/results.png) |
| **Details:** why a document got its level | ![Details](docs/screenshots/details.png) |
| **Email:** attachments classified as they arrive | ![Email](docs/screenshots/email.png) |
| **Email setup:** one-time Gmail connection | ![Email setup](docs/screenshots/email-setup.png) |

## Quick start (Windows)

```powershell
git clone <your-repository-url> docclass
cd docclass
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
# edit .env to choose the model (DEPLOY.md, step 3)
scripts\start.ps1
```

Open http://127.0.0.1:8765.

## Guides

| Guide | Contents |
|---|---|
| [DEPLOY.md](DEPLOY.md) | Install, choose the model, run in the background, update, security |
| [docs/GMAIL.md](docs/GMAIL.md) | Connect Gmail and classify attachments automatically |
| [docs/REFERENCE.md](docs/REFERENCE.md) | How classification works, configuration, command line, testing |

## Security

- The dashboard only listens on `127.0.0.1`.
- External processing is off until you switch it on.
- Secrets are masked in reports and logs.
