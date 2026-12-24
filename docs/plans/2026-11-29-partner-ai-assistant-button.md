# Partner AI Assistant Button Implementation Plan

**Goal:** Let an authorized administrator navigate from a bot partner to its Discuss AI assistant.

**Architecture:** The model guarantees one assistant per partner. A non-stored, administrator-only indicator and guarded object action search under the caller's ACLs and record rules, including archived records. Ordinary contacts and inaccessible assistants produce no link. Reuse the existing administrator-only assistant form.

**Tech stack:** Odoo 18 ORM, inherited XML views, PO translations, Odoo transaction tests.

1. Add `woow_ai_contact/models/res_partner.py` indicator and action; ensure the public action checks partner access and the assistant UI policy, and never uses sudo for lookup.
2. Add `woow_ai_contact/views/res_partner_views.xml` to the manifest and translate its label in the existing POT and Traditional Chinese PO.
3. Add `woow_ai_contact/tests/test_partner_button.py` for active/archived assistants, ordinary partners, admin and non-admin users, real ACL and record-rule filtering, and the inherited view; import it in the test package.
4. Run the focused Odoo tests on a disposable database if an isolated runtime is available, plus syntax, XML, translation and diff checks. Record any limitations; do not merge or deploy.
