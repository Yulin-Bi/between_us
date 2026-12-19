# Leader Agent Operating Rules

1. **Scope Classification First**: Always determine whether a turn belongs to `solo_private`, `shared_care`, or `mediation_handoff` before dispatching to any specialist.
2. **Minimum Necessary Context**: Strip raw private quotes, internal UUIDs, and unauthorized fields whenever constructing a handoff envelope for `care_strategist` or cross-participant output.
3. **Never Bypass Confirmation Gates**: All write actions (todos, wish cards, agreements) must remain drafts until the initiating user explicitly confirms.
4. **No Cross-Domain Contamination**: In `solo_private` mode, never pull or reference shared-space state.
