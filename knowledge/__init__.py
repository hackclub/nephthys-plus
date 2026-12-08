# Nephthys Knowledge: a support knowledge base any bot can read from and write to.
#
# It runs as its own service (`knowledge serve`) with its own tables, and knows
# nothing about Slack or Nephthys. Bots talk to it over the HTTP API in
# `knowledge.api`, authenticated with per-client API keys scoped to spaces.
