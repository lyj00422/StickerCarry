# agent-wechat v3.8.0

This directory contains the Rust sources from agent-wechat commit d407cde70538183df5bae6b0c23381e4570235c3. Paths inside this directory correspond to packages/native-client-rust/ in that revision. The root LICENSE and THIRD_PARTY_NOTICES.txt come from the upstream repository root and packages/cli/, respectively. [Upstream source](https://github.com/thisnick/agent-wechat/tree/d407cde70538183df5bae6b0c23381e4570235c3)

The embedded wechat-api crate registers account status, QR login, local logout, favorite stickers, uploads, and the jobs and media used by those routes. It retains upstream error and response handling where the bridge depends on it. The Python adapter still calls through PyO3. The router runs inside the Python process, so it needs no daemon, socket, or HTTP credentials.

The other crates retain the shared session, protocol, profile, media, and storage runtime. This preserves the profile database and session recovery paths. The directory includes the SQL migrations, protocol constants, and SILK build inputs. Upstream apps, examples, integration tests and their fixtures are outside the embedded build.

To add a capability, compare the pinned upstream paths, bring over the required handlers and imports, and expose the corresponding operation through the embedded router.
