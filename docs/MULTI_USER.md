# What several users would need

Not built. Hearth is for one person on one Mac. Before anyone else uses the same copy, it would need at least:

- Accounts with passwords or passkeys, and a session for each person instead of one token
- A database, index, cache, history and audit log for each person, each with its own key
- Tiers, projects and file access decided for each person, and approvals bound to who gave them
- Quotas for each person, since free limits belong to one account. Most vendors do not allow sharing one
- TLS and a real network design. Today the page answers on 127.0.0.1 only
- The sandbox run as a separate system user, so that one person's command cannot read another's files
- Contracts with vendors, a privacy notice, and a way to delete one person's data from backups
- A review of this design by someone who did not write it
