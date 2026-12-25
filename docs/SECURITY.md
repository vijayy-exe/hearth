# Security rules and proofs

| Rule | Where enforced | Test |
|---|---|---|
| Allowlist checked before network | policy/engine.py `check` | test_refusal_happens_before_any_provider_call |
| Stale, future or missing review disables | `is_fresh` | test_unverified_and_stale_models_refused, test_future_review_date_is_not_fresh |
| Config cannot relax the hard rules | `hard_rule`, `load_policy` | test_hard_rules_beat_the_config, test_policy_cannot_be_loosened |
| Config in the current directory ignored | config.py | test_config_in_current_directory_is_ignored |
| Unsure means private | `resolve_tier` | test_default_tier_is_private_when_unsure |
| No leak via fallback | router `run` | test_private_failure_does_not_leak_to_cloud |
| No leak via chat history | cli.py `chat` | test_chat_drops_history_when_going_public |
| Ollama must be local, proxies ignored | providers/ollama.py | test_ollama_must_be_local, test_ollama_ignores_proxy_env |
| No fallback after partial stream, max two | router `run` | test_no_fallback_after_partial_stream, test_at_most_two_fallbacks |
| Cooldown and quota | store/db.py | test_rate_limit_sets_cooldown, test_quota_and_latency_ranking |
| Files: root, symlinks, blocked paths, size | fileguard.py | test_blocked_paths, test_symlinks_and_parents_cannot_escape, test_size_cap_and_binary |
| Approval fits one exact action, once | tools/approvals.py | test_approval_is_exact_single_use_and_audited |
| Sandbox: network, writes, secrets, limits | tools/sandbox.py | test_sandbox_* |
| Patches cannot touch blocked paths | `apply_patch` | test_patch_paths_are_guarded |
| Delegate gates and separate worktree | tools/delegate.py | test_delegate_* |
| Secrets scrubbed from subprocess env | secrets.py | test_scrubbed_env_removes_secrets |
| File text marked as data, models have no tools | providers/base.py | test_context_is_marked_as_data, test_data_stays_one_json_string |
| Weak models only summarize untrusted text | router `floor` | test_weak_models_do_not_answer_questions_about_untrusted_text, test_floor_allows_only_plain_summaries |
| Failed injection evals override the config | router `floor` | test_a_failed_injection_eval_overrides_the_config |
| Internal needs a no train check under 90 days old | `hard_rule` | test_internal_needs_a_recent_no_train_check |
| Cloud needs a recent billing check by a person | `check` | test_billing_expires_on_the_day_after_the_last, test_billing_confirm_needs_a_person_and_records_the_date |
| Long input is read locally | longread.py | test_notes_are_taken_privately_even_for_a_public_question |
| Flagged cases keep their tier | feedback.py | test_flag_review_makes_a_case_that_keeps_its_tier |
| Encryption at rest, key only in Keychain | store/crypto.py | test_encrypt_* |
| Wipe needs a person | cli_data.py | test_wipe_needs_confirmation_and_spares_other_files |
| Daemon needs the Keychain token, socket is private | daemon.py | test_daemon_refuses_a_wrong_token_and_serves_nothing, test_daemon_streams_answers_and_reports_health |
| Daemon has no tool or approval operation | daemon.py | test_daemon_has_no_tool_or_approval_operation |
| No second answer after the daemon took a question | session.py `routed` | test_ask_falls_back_only_before_the_question_is_sent |
| Logs hold no questions and stay private when rotated | daemon.py | test_questions_never_reach_the_log, test_log_rotates_and_is_private |
| A job retry never switches model after partial output | jobs.py | test_no_other_model_after_a_partial_answer |
| Backups keep encryption, restore is checked first | store/backup.py | test_backup_and_restore, test_a_damaged_backup_changes_nothing, test_restoring_an_open_backup_keeps_encryption_on |
| Project notes stay in their tier | projects.py | test_project_notes_never_go_to_a_more_exposed_tier |
| Asking again cannot change the tier | talk.py | test_again_keeps_the_tier |
| Delegate approval covers the commit | tools/delegate.py | test_delegate_approval_covers_the_commit_and_times_out |
| Dashboard only on 127.0.0.1, exact Host | daemon.py `web`, web/guard.py | test_dashboard_listens_on_loopback_only, test_host_is_exact |
| Every page needs the session cookie | web/guard.py | test_every_page_needs_the_session |
| Every change needs CSRF token and Origin | web/guard.py | test_every_change_needs_csrf_and_origin, test_other_sites_and_methods_are_refused |
| Login link once, cookie HttpOnly and SameSite Strict | web/guard.py | test_login_link_works_once_and_sets_a_strict_cookie |
| Rate limits on login and approval | web/guard.py | test_login_and_approval_are_rate_limited |
| Strict content policy, no inline code | web/guard.py | test_headers_and_no_inline_code, tests/test_browser.py |
| Model output never becomes live HTML | web/render.py | test_model_output_cannot_become_live_html |
| Keys never reach the browser | web/app.py | test_keys_are_never_sent |
| Page approval fits one exact hash, hidden characters shown | tools/inbox.py | test_approval_shows_the_exact_request_and_needs_its_hash |
| Private chat stays local on the page too | web/app.py `build` | test_private_chat_never_reaches_the_cloud, test_chat_cannot_change_tier_midway |
| Settings and models written only when valid | config.py | test_settings_are_validated_and_keep_comments, test_model_changes_are_written_and_checked |
| Vendored script matches its hash | web/static/vendor | test_vendored_files_match_their_hashes |
| Terminal control characters removed | cli.py `clean` | test_control_characters_are_removed |
| Audit log tamper evident | store `audit` | test_exact_cache_and_audit_chain, test_audit_chain_with_two_writers |

## Known limits
- Browsers share cookies between ports of one address. A different program that serves pages on 127.0.0.1 receives the
  dashboard cookie if you visit it in the same browser. Do not open local servers you do not trust, or use
  Settings, Sign out everywhere afterwards.
- A program running as you can read the Keychain token if you allow it, and can then approve things. Hearth protects
  against web pages, files and models, not against software already running in your account.
- Encryption is off until you run `ask encrypt`. It protects the file, not a Mac that is unlocked and signed in as you.
- Deleted rows and the old unencrypted file may still be readable on the disk or in backups made earlier.
- The injection cases are short and written by us. They lower the risk, they do not remove it.
- Someone with access to your account can rewrite the whole audit chain or cut entries off its end.
- The sandbox uses Apple's `sandbox-exec`, which Apple marks as deprecated. Without it, commands are refused.
- A sandboxed command can read ordinary files outside the folder. It cannot send them over the network.
- A delegate runs with network access and outside the sandbox. The worktree keeps its work apart, it is not a cage.
- A model can still be misled by text in a file. It can give a wrong answer, but it cannot act.
