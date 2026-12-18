# Security

Do not include access tokens, app secrets, owner login codes, messages, screenshots
of customer conversations, or databases in issues or pull requests. Report a
vulnerability privately through GitHub's security reporting feature when enabled.

Run one deployment per Instagram account with a separate database and secrets.
Use HTTPS for a public deployment. Keep data and backups outside the repository.
Public source code does not grant access to the original author's deployment.
Review generated replies and content before enabling any automation.

If a token leaks, revoke it in Meta, replace it on the server, pause automation,
and check account activity. Deleting a committed secret does not revoke it.
