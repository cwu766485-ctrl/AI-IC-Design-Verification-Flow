# M4.1 remaining blockers

| Item | Status | Evidence and remaining criterion |
|---|---|---|
| Fresh agent execution boundary | BLOCKED | No usable independent model launcher is available in this host environment. The current conversation has intentionally read private diagnosis history and the current workspace permits unrestricted filesystem access. A shell sandbox is available, but an external model runner with verified isolation and no inherited history is needed. Complete two matched trials using the handoff/freeze contract. |
| Matched resource budgets | BLOCKED | Model identifier, actual reasoning effort and budget are not established for an external session. Pass identical explicit settings to both handoffs and record actual provider metadata. |
| Frozen real diagnosis and patch | NOT_RUN | Only mock freeze/scoring exists. Obtain independent artifacts and trusted attestation before scoring. |
| Full regression plan qualification | BLOCKED | DSM and NutShell now have qualified private targeted/hidden variants and existing block/cache functional tests on known-correct RTL. Full DSM TX product UVM and XPM, NutShell original Verilator coverage/Picker/Toffee flow, and NMA full CCL plan qualification remain pending. All actual independent candidate regressions remain unrun. |
| Semantic checker and specification review | NOT_RUN | Static RTL-only and assertion-directive checks are implemented. Reviewer must verify candidate semantics, including changes to inputs of assertions and any case-specific hardcoding. No real candidate exists yet. |
| Actual A/B measurements | NOT_COMPARABLE | Two export shapes and identical packet hashes were verified. No independent session or matched model/tool telemetry exists. |
| Licensed candidate execution | NOT_RUN | VCS works for all six reproductions. Run the candidate validation only after independent response freezing; reference controls are separate. |
| Coverage/formal and signoff | NOT_RUN | New reproductions use assertions; no new coverage merged database or formal/PPA result was produced. |

Local private evaluator directories are intentionally outside source control.
The evaluator must retain these artifacts and prevent their exposure when
building the external bundle. Same-user file permissions and hashes do
not guarantee hostile-process isolation. Semantic review and externally
validated execution provenance have no automatic substitute.

M4.1 remains open. M5 implementation has not started.
