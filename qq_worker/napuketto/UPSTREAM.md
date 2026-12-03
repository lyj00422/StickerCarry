# Napuketto 0.20.0

The MIT-licensed TypeScript comes from Napuketto at commit 02160100825ebfdca03347fa4635641733d3cfe3. The corresponding upstream paths start at packages/kernel/ and packages/loader/. [Napuketto source](https://github.com/NapukettoDev/Napuketto/tree/02160100825ebfdca03347fa4635641733d3cfe3)

The local entry.ts files select self-host login, session activation, and Windows QQ discovery and startup. The kernel keeps the service adapters used by the host. The self-host module drops the diagnostic entry points. The loader limits startup and acquisition to Windows x64. To add QQ operations, extend host.cjs and bring in the needed modules from their upstream paths.

The build downloads the checksum-pinned @napuketto/loader 0.20.0 archive to extract the prebuilt Windows QQNT compatibility DLL, 7-Zip, and their notices. The DLL source submodule at commit 68827c0061df50f223b6b9429ce5618ae42bc1ba requires access from Napuketto. The upstream NOTICE.md accompanies the DLL in the runtime. [DLL submodule](https://github.com/NapukettoDev/Napuketto-Native/tree/68827c0061df50f223b6b9429ce5618ae42bc1ba) · [7-Zip source](https://github.com/ip7z/7zip/tree/26.02)
