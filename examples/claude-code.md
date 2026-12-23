# Claude Code

Register the server for one project only (stored in `.mcp.json` in the project root).
`--env` takes several values, so put another option between it and the server name.
Replace `<path-to-repo>` with the folder where you cloned this repository.

Windows (PowerShell):

```powershell
claude mcp add --env AWS_PROFILE=cloudops-mcp --transport stdio --scope project cloudops -- "<path-to-repo>\.venv\Scripts\cloudops-mcp.exe"
```

macOS / Linux:

```bash
claude mcp add --env AWS_PROFILE=cloudops-mcp --transport stdio --scope project cloudops -- <path-to-repo>/.venv/bin/cloudops-mcp
```

The resulting `.mcp.json` looks like [`mcp.json.example`](mcp.json.example). It contains a local path, so it is listed in `.gitignore`.

Non-interactive run that may use only the cloudops tools:

```bash
claude -p "Using the cloudops tools, what in my AWS account in eu-west-3 is costing me money for nothing?" --strict-mcp-config --mcp-config .mcp.json --allowedTools "mcp__cloudops__*"
```
