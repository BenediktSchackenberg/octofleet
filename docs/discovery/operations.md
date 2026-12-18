# Operating discovery

[Discovery](README.md) › Operating discovery

The discovery key: generating it, backing it up.

## The discovery key

Account passwords are stored encrypted with a Fernet key from `OCTOFLEET_DISCOVERY_KEY`. Without
it, accounts cannot be saved (the API answers 503). Generate one on the server:

```bash
docker compose exec backend python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put it into `.env` as `OCTOFLEET_DISCOVERY_KEY=<key>` and restart the backend
(`docker compose up -d backend`). Back the key up with the database backup, but store it
separately: the database alone does not reveal the passwords, the two together do. Keep it stable:
with a new key the stored passwords cannot be read, and every account must get its password again
(**Edit**, enter the password).
