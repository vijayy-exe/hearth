# Decisions, 2026-12-25

- **Name.** The product is Hearth. The command stays `ask`, and the Python package, Keychain service and data folder
  keep their old names.
- **No socket daemon.** The plan had a Unix socket daemon with a token and launchd. The only feature that needed it
  was `ask --bg`. A worker process that drains the SQLite queue and exits does that with no open socket, token or
  login item. Ollama already keeps the model warm.
- **Config is not read from the current directory.** A cloned repository could otherwise ship its own allowlist.
- **Hard rules live in code.** Private content to a cloud provider, Gemini outside public, Ollama cloud models and
  OpenRouter models without `:free` are refused even if the config allows them.
- **Local reviews renew themselves in chat.** The review of a local model is that Ollama reports it installed, so a
  program can do it. Cloud reviews need a person.
- **8 GB of RAM.** The plan assumed 16 GB. The 9B model is replaced by the three models already installed. Windows
  are 8K tokens, and 16K for the long input model.
- **Tools are commands for a person.** No model can call a tool, so an instruction hidden in a file has nothing to
  trigger.
- **No reranker.** Keyword and vector ranks are merged instead. A reranker needs another model in memory.
- **Phase 3 is mostly out.** Notes are built. The agent loop and MCP servers are not: they need new dependencies and
  would let models call tools.
- **Public questions go to the cloud first.** Chosen by the account holder on 2026-12-25 for better and faster answers.
  Local models take over if the cloud model fails before output or its quota ends. Private routing is unchanged.
