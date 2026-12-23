# Security policy

Sightline reads repository files and can expose paths, declarations, and import relationships to the agent using its CLI or MCP server. Treat its output as repository content: it may include names or code details that should not be sent to an untrusted model or service.

## Supported versions

Security fixes are made against the latest version on `main`. Older versions may not receive patches; upgrade before reporting a finding if practical.

## Reporting a vulnerability

Please report suspected vulnerabilities privately to the repository owner through GitHub's **Report a vulnerability** action (Security tab → Advisories → Report a vulnerability). Include the affected version or commit, reproduction steps, impact, and any proposed mitigation. Do not include live credentials, private repository contents, or a weaponized exploit beyond what is needed to reproduce the issue.

If private vulnerability reporting is unavailable, contact the maintainer through a private channel listed on their GitHub profile. Please allow time for a response before public disclosure.

## Scope

Relevant reports include path traversal, unintended disclosure outside the selected repository, unsafe handling of untrusted repository content, denial of service from crafted inputs, or a tool response that misrepresents scan completeness or budget boundaries in a security-relevant way.
