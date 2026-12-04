# Fitbit source for the private Wellbeing Sheet

The [setup playbook](../../docs/integrations/fitbit-google-health.md) makes the optional Google Health source discoverable from the normal agent entry point. The portable script uses the participant's own Google account and Sheet. Health requests use a separate read-only credential. Wearable totals and optional reconciled account-wide steps remain distinct.

The source pilot observed an unattended Sheets write and an independent Dot readback for account-wide steps. Device-specific live acceptance remains open. The public template was exercised with synthetic Apps Script, OAuth, Sheets and Google Health responses for account isolation, profile waiting, trigger reuse, step-source opt-in, daily upserts, and managed-tab rename and deletion handling. The pilot and public template checks are separate evidence.
