# veil

100% offline local data masking and unmasking CLI for Windows / PowerShell. Sanitize Excel (`.xlsx`), CSV, Word (`.docx`), PDF, plain text, and clipboard snippets before sending them to an LLM, then restore real names and unscale prices from the LLM's reply using a local session vault.

## Quick Setup (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[all]"
```

## Common Commands

```powershell
# Mask and unmask directly from your Windows clipboard
veil clip --preview
veil clip
veil unclip

# Mask files (Excel, CSV, Word, PDF -> Markdown, or plain text)
veil mask .\sample.xlsx --preview
veil mask .\sample.xlsx
veil mask .\coa.pdf
veil mask .\coa.pdf --pdf-redact

# Unmask a masked or LLM-generated file
veil unmask .\sample_masked.xlsx

# Manage sessions and custom entities
veil session new coa-review
veil session show
veil entities add CLIENT "PT Alpha Food" --alias "Alpha Food" --alias "PAF"
veil entities list
```

## Config & Vault Location

Runtime config and session vaults are stored in `~/.veil/` (override with the `VEIL_HOME` environment variable):
- `~/.veil/config/entities.yaml` — recurring companies, clients, suppliers, products, people, and aliases
- `~/.veil/config/patterns.yaml` — regex patterns and spreadsheet column-header rules
- `~/.veil/sessions/<session_id>.json` — reversible token map and secret proportional scale factor `k`
