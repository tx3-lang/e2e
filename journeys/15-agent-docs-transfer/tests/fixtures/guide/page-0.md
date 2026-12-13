---
title: Use Tx3 protocols with AI agents
---

Fluent is published as the container image `ghcr.io/tx3-lang/tx3-fluent`, version `v0.1.0`.

```sh
mkdir -p ~/fluent/registrations/transfer_preprod
cd ~/fluent/registrations/transfer_preprod
curl -fsSLO https://raw.githubusercontent.com/tx3-lang/tx3-fluent/3ba91d1b1a8bab285db4a941e0c557ba4d558163/deploy/hosted/registrations/transfer_preprod/registration.toml
curl -fsSLO https://raw.githubusercontent.com/tx3-lang/tx3-fluent/3ba91d1b1a8bab285db4a941e0c557ba4d558163/deploy/hosted/registrations/transfer_preprod/SKILL.md
```

`registration.toml` names the registry (`https://oci.tx3.land`) and the reference (`open-tx3/transfer:0.1.1`).

```toml
[networks.preprod]
trp_url = "https://cardano-preprod.trp-m1.demeter.run"
trp_api_key_env = "TRP_PREPROD_API_KEY"
```

```sh
docker run --rm -v ~/fluent:/data ghcr.io/tx3-lang/tx3-fluent:v0.1.0 \
  fluent registrations check --config /data/fluent.toml
```

```json
{
  "mcpServers": {
    "tx3-fluent": {
      "command": "docker",
      "args": [
        "run", "-i", "--rm",
        "-e", "TRP_PREPROD_API_KEY",
        "-v", "/home/you/fluent:/data",
        "ghcr.io/tx3-lang/tx3-fluent:v0.1.0",
        "fluent", "serve", "--stdio", "--config", "/data/fluent.toml"
      ],
      "env": {
        "TRP_PREPROD_API_KEY": "<your preprod TRP API key>"
      }
    }
  }
}
```

For one complete run, see [the Transfer example on preprod](/tx3/consuming/agents/transfer).
