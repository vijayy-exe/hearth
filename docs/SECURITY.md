# Security rules and proofs

## Report a problem
Open an [issue](https://github.com/vijayy-exe/hearth/issues) that says only that you found a security problem and which
part it is in. Leave out the details and any key, mail or private text, since issues are public. You will be asked for the
rest in private. One person maintains Hearth, so there is no promised answer time. Only the newest version gets fixes.

## Rules

| Rule | Where enforced | Test |
|---|---|---|
| Allowlist checked before network | policy/engine.py `check` | test_refusal_happens_before_any_provider_call |
| Stale, future or missing review disables | `is_fresh` | test_unverified_and_stale_models_refused, test_future_review_date_is_not_fresh |
| Config cannot relax the hard rules | `hard_rule`, `load_policy` | test_hard_rules_beat_the_config, test_policy_cannot_be_loosened |
| Config in the current directory ignored | config.py | test_config_in_current_directory_is_ignored |
| No key or password goes to a cloud model | policy/keyscan.py, router `decide`, tools/delegate.py `payload` | test_a_key_never_goes_to_a_cloud_model, test_naming_the_model_does_not_get_a_key_out, test_a_task_with_a_key_is_not_delegated |
| Unsure means private | `resolve_tier` | test_default_tier_is_private_when_unsure |
| No leak via fallback | router `run` | test_private_failure_does_not_leak_to_cloud |
| No leak via chat history | cli.py `chat` | test_chat_drops_history_when_going_public |
| Earlier chats: private ones never reach a cloud model, whatever is claimed, linked or changed since | context.py `label`, `refused` | test_context.py |
| Earlier chats join a public question only when a person says so for it | session.py `remember`, context.py `wanted` | test_context.py, test_memory_ui.py |
| A project's chats stay in it | context.py `refused` | test_context.py, test_a_question_keeps_its_project |
| Lines from earlier chats are data, and untrusted if their source was | context.py `fit`, providers/base.py | test_context.py |
| Ollama must be local, proxies ignored | providers/ollama.py | test_ollama_must_be_local, test_ollama_ignores_proxy_env |
| No fallback after partial stream, max two | router `run` | test_no_fallback_after_partial_stream, test_at_most_two_fallbacks |
| Cooldown and quota | store/db.py | test_rate_limit_sets_cooldown, test_quota_and_latency_ranking |
| Files: root, symlinks, blocked paths, size | fileguard.py | test_blocked_paths, test_symlinks_and_parents_cannot_escape, test_size_cap_and_binary |
| Approval fits one exact action, once | tools/approvals.py | test_approval_is_exact_single_use_and_audited |
| Sandbox: network, writes, secrets, limits | tools/sandbox.py | test_sandbox_* |
| A PDF or picture cannot read other files, write, start programs or reach the network | reader.py | test_reader.py |
| Mail is in no file that is backed up, and a deleted text leaves the word index | store/words.py | test_recall.py |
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
| Paid models: off, named only, never automatic | `check`, router `paid_rule` | test_shipped_paid_models_are_off_priced_and_public_only, test_paid_is_never_chosen_for_you, test_a_paid_model_is_never_a_fallback |
| Paid models never see private text | `hard_rule` | test_paid_never_sees_private_text_whatever_the_config_says |
| Monthly limit holds, also with two processes | store/db.py `reserve` | test_a_call_that_could_pass_the_limit_is_refused_before_the_network, test_two_processes_cannot_both_take_the_last_of_the_limit |
| An unknown bill counts in full, no second charge | router `run` | test_an_unknown_bill_counts_in_full, test_a_refused_request_costs_nothing_but_a_lost_one_does_and_is_not_retried |
| Text from files and pages keeps the thinking setting that passed the injection evals | providers/openai_compat.py | test_light_thinking_is_for_plain_questions_only |
| A free cloud model needs every key, a limit and a billing check | `turn_on` in cli_setup.py | test_ask_cloud_turns_on_the_shipped_backup, test_cloud_setup_needs_key_limit_and_billing |
| Thinking that a vendor does not limit is set aside | `worst_cost`, providers/openai_compat.py | test_thinking_without_a_ceiling_is_set_aside_too, test_grok_reports_its_bill_and_thinks_only_when_that_is_set_aside |
| The paid Gemini key is apart from the free one | `hard_rule`, providers/gemini.py | test_paid_only_goes_to_the_known_vendors, test_paid_gemini_has_a_ceiling_and_counts_thinking |
| Paid keys only from the Keychain, only to the vendor | providers/anthropic.py, `hard_rule` | test_claude_streams_with_our_key_and_a_ceiling, test_paid_only_goes_to_the_known_vendors |
| A check stays in the tier of the answer | second.py `run` | test_a_private_answer_is_checked_on_this_mac, test_a_public_default_does_not_open_a_private_answer |
| An answer cannot talk the checker into agreeing by its form | second.py `verdict`, providers/base.py `check_text` | test_the_answer_is_data_and_counts_as_such, test_no_verdict_is_never_agreement |
| A paid model checks only when named | second.py | test_a_paid_model_only_when_named |
| Nothing is looked up on the web before a person turns it on | facts.py `add` | test_it_is_off_in_the_shipped_settings, test_settings_from_before_this_version_are_off |
| Only public questions are looked up, also when asked again | facts.py `add`, web/app.py | test_only_public_questions, test_a_private_conversation_cannot_go_out, test_a_private_question_asked_again_cannot_go_out |
| Only the question goes to Wikipedia, and to no other host | facts.py | test_only_the_question_goes_out, test_the_language_cannot_name_another_place, test_a_redirect_is_not_followed |
| A page cannot pose as another source | facts.py `plain` | test_a_page_cannot_pose_as_another_source |
| Mail cannot join a public question asked again | web/app.py | test_mail_cannot_join_a_public_question_asked_again |
| Mail and calendar only after a yes | assistant/desk.py `refresh` | test_nothing_is_read_before_a_person_connects |
| The helper can only read | assistant/helper.js | test_helper_script_can_only_read |
| Gmail only after a yes, one server, certificate checked | assistant/gmail.py, cli_assistant.py | test_only_googles_server_over_a_checked_connection, test_without_a_saved_password_nothing_is_contacted |
| Gmail is only read | assistant/gmail.py | the made up server in test_gmail.py fails every test that sends another command |
| The Gmail password stays in the Keychain, is never shown and can be removed | cli_assistant.py | test_setup_saves_the_password_only_in_the_keychain_and_off_removes_it, test_password_and_mail_leave_no_trace |
| A refused password is not tried again by itself | assistant/desk.py | test_a_refused_password_is_not_tried_again_by_itself |
| Mail copy is private, apart, and follows encryption | assistant/desk.py | test_mail_is_kept_apart_private_and_only_while_connected, test_an_unencrypted_desk_never_sits_beside_an_encrypted_database |
| Mail goes to models on this Mac only | assistant/write.py, web/app.py | test_model_text_stays_on_this_mac_and_is_not_saved, test_chat_can_ask_about_mail_only_in_private |
| Mail text cannot add links or scripts to a page | web/templates/today.html | test_today_page_shows_facts_and_safe_links |
| Notifications carry no private text | assistant/__init__.py | test_reminders_repeat_snooze_and_tell_once |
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
| The menu bar app sees one key only and has no permission | menubar.swift `listen`, menubar.py `build` | test_the_app_can_not_watch_keys_or_other_apps, test_the_app_compiles_and_starts_nothing_by_itself |
| Its window opens nothing but Hearth's page | menubar.swift `decidePolicyFor` | test_the_app_compiles_and_starts_nothing_by_itself, test_a_login_link_leads_only_to_pages_of_hearth |
| Its login item needs a yes and holds no secret | cli_menu.py, menubar.py `plist` | test_nothing_happens_without_a_yes, test_the_login_item_holds_no_secret |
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
