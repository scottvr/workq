What you have to do:

- **If your `.workq/settings.toml` has an IRC chat without `channel`:** it was off, and can now be used in a channel named after your GitHub repo. Set `channel` if you want another one, above all if the repo is private, because its name then shows on the chat server.

What is new:

- **Default chat channel:** an IRC chat without `channel` uses `#OWNER_REPO`, in lower case, from the GitHub repo that the clone pushes to. `workq settings` shows it as a default, and `channel` overrides it. A name of more than 64 characters is an error that asks for `channel`.

Claim format: unchanged.
