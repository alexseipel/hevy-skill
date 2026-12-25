# Security

## Report a vulnerability

Use [private vulnerability reporting](https://github.com/alexseipel/hevy-skill/security/advisories/new),
not a public issue. Leave your Hevy API key and training data out of the
report.

Only the latest release gets fixes. A problem in the Hevy API itself belongs to
Hevy, not here.

## What counts

- The client or the skill leaking `HEVY_API_KEY`, into a file, a log, a URL or
  another host.
- A write reaching an account without `--yes`.
- Training data reaching disk without `cache enable`.
- API content, such as a workout title, that makes the client run code.

## If your key leaked

Revoke it at `https://developers.hevy.com/api-key`. It reads and changes the
whole account and carries no scopes.
