# FreeHand PLE candidate

Phase 11D is a development fork of 4f05b74. The bundled Microsoft FreeHand runtime is unchanged.
The continuation guard in worker.py independently adapts the one-pending-compaction principle
from microsoft/FreeHand v0.1.6 commit e4bfb390e25f8eba3b4c84c55d342aa4ec1b617c,
src/freehand/runtime/agent.py (run_turn, upstream change 3e8d752). It retains local SIWC stop
semantics. See upstream/FREEHAND-LICENSE. No upstream paid keepalive, UI or provider upgrade.
The checkpoint observer for declared Python deliveries is local code. No external task solutions
or code from erjadi's public research log are embedded.

Imported from adapter 99e1b023ee0e85d971c4703fc4639846db2b59ba. The unmodified Freehand runtime and prompt come from c6cf586ae2cf9819b6ac9084a6e5b9c9339fef23. Retain upstream/FREEHAND-LICENSE. The PLE bridge is retained byte-for-byte from the adapter. See PLE-LICENSE and capabilities/SOURCES.md for the separate AEGIS notice. The provider guard, observations and optional project helper are local changes. The helper uses available task-side packages only.


Phase 11E is an independent fork of 654e56363d0a1a235bc33d3dddbc290ce78c2ecc.
The adapter uses only evaluator-provided credentials. Development uses the
declared local model. Sponsor testing changes the declaration only. No host
authorization, plans, datasets, mocks or score records ship in this entry.
Original adapter changes are licensed under Apache-2.0 in LICENSE.
The standalone gateway authentication and connection guard from Phase 11D
remain in the host research repository, outside this entry.

The unmodified Python modules and py.typed in websockets/ come from the
PyPI websockets 15.0.1 pure Python wheel, SHA-256
f7a866fbc1e97b5c617ee4116daaa09b722101d4a3c170c787450ba409f9736f.
Copyright Aymeric Augustin and contributors. See WEBSOCKETS-LICENSE.
https://pypi.org/project/websockets/15.0.1/

# Project file readers

The marked reader block in evidence_task.py adapts harness/readers.py from
[nsuderman/ple-engineering-harness](https://github.com/nsuderman/ple-engineering-harness/blob/13207d9dd32e9cf10ba69a363a2502e8851cad1f/harness/readers.py)
under the Apache License, Version 2.0 (see SUDERMAN-LICENSE). Modified in Phase 38 to consume verified
bytes in memory. The caller bounds archive expansion, assigns derived locators and distinguishes selected
text from file identity. The remainder of the upstream harness, prompts and historical data are excluded.
