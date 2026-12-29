# Private Wi-Fi mobile access (Windows host, Android browser)

Mobile access is optional and disabled by default. After its ordinary desktop/MCP
startup, `start.py` now reuses or starts the separate HTTPS gateway only when it
is already configured and enabled. Desktop HTTP stays at `http://127.0.0.1:8080`;
MCP/tunnel startup and IB connections keep their existing behavior. Do not bind
`web_server.py` to `0.0.0.0` or open ports 8080/8081.

## Architecture and decision

The desktop handler also serves privileged APIs and MCP. Widening its listener
would expose that whole surface. A general reverse proxy would still need a
carefully maintained read-route policy and an authentication service. Instead,
`mobile_access.py` is a separate, opt-in HTTPS reader using the standard library.
It binds one chosen RFC1918 IPv4 address, normally port 8443, and forwards only
the enumerated saved-data GET routes in `READ_ROUTES` to fixed loopback port 8080.
It never starts/imports the application, brokers, background jobs or MCP.

The gateway requires PIN/password sign-in over TLS 1.2+, uses random server-side
8-hour sessions and Secure/HttpOnly/SameSite=Strict host-only cookies, and denies
cross-origin requests and unexpected Host headers. Login has a shared limit of
10 attempts/minute, including successful attempts; 16 concurrent connections
and 32 sessions bound its resource use. Wi-Fi membership does not grant access.
The single credential authorizes all saved portfolio/company data, not separate
accounts. Use this on a trusted personal Windows PC; a compromised Windows user
or unlocked authenticated phone is outside this boundary.

Both the gateway and loopback backend enforce the same explicit read policy.
The backend opens mobile SQLite connections with `mode=ro` and `query_only=ON`
in a request-local context. Work status reads skip schema initialization. The
gateway requires the backend's `enforced-v1` acknowledgement and fails closed on
an older server. Workers and ordinary desktop requests keep writable connections.
No mobile request may refresh quotes, contact TWS, change a valuation, dispatch
an agent, approve/save a result or mutate a journal. Only login/logout POSTs are
handled, by the gateway itself. No forwarding of credentials, headers, request
bodies, redirects or proxy environment settings is performed.

Available: Analysis/company details, historical saved versions and scenarios,
cached portfolio data, News Monitor, company News and Work Review progress/graph.
Unavailable: MCP, admin/configuration, trading, action plans, simulations,
AI operations, broker refresh, backups, recovery APIs and archive downloads.
Graph cards still show progress and recorded metadata; original-file downloads
are intentionally desktop-only. New API routes remain denied until reviewed.

## 1. Install only when evaluation work is idle

Merge/update the checkout and restart the desktop app only after all active
evaluations have finished or have been safely stopped through their existing
workflow. This PR does not deploy or restart anything. The gateway needs the
updated backend read-only guard, so starting it against an older running server
returns "Desktop data unavailable" instead of bypassing protection.

Keep the ordinary `py start.py` procedure. In examples below, run commands from
the repository and use the same venv Python you normally use for BakingMoney.
There is no Windows boot/login task or service. The optional gateway starts only
when this launcher is run and the existing per-PC opt-in is enabled. Installing
or merging this change does not start a gateway or restart any existing service.

## 2. Identify the private interface

In PowerShell (no elevation needed):

```powershell
.\tools\mobile_access.ps1 -Action Inspect
```

This prints only existing Private interfaces with RFC1918 IPv4 addresses and
their exact subnet. Example: `192.168.10.40`, `192.168.10.0/24`, `Wi-Fi`.
Choose the home Wi-Fi interface, not a VPN, guest or corporate/public network.
The script does not change Windows network profiles. Reserve the PC's IP in
your router's DHCP settings if desired; this does not require port forwarding.
Use the actual values in place of the examples below.

## 3. Create and protect a local certificate

Install [mkcert from its official project](https://github.com/FiloSottile/mkcert)
and put `mkcert.exe` on PATH. It creates a private local certificate authority;
no public domain, public CA, tunnel or internet-facing listener is required.
Create protected directories outside the repository and OneDrive:

```powershell
$env:CAROOT = Join-Path $env:LOCALAPPDATA 'BakingMoney\MobileCA'
$staging = Join-Path $env:LOCALAPPDATA 'BakingMoney\MobileStaging'
.\venv\Scripts\python.exe -c "from mobile_access import protect_private_directory; from pathlib import Path; import os; protect_private_directory(Path(os.environ['CAROOT'])); protect_private_directory(Path(os.environ['LOCALAPPDATA'])/'BakingMoney'/'MobileStaging')"
mkcert -cert-file (Join-Path $staging 'server.pem') -key-file (Join-Path $staging 'server-key.pem') 192.168.10.40
.\venv\Scripts\python.exe mobile_access.py configure --bind 192.168.10.40 --subnet 192.168.10.0/24 --cert (Join-Path $staging 'server.pem') --key (Join-Path $staging 'server-key.pem')
```

Choose either a **4-digit PIN** (ASCII digits, including leading zeroes) or a
unique password of **16 to 256 characters**, and enter it identically twice.
Save it in your password manager. Neither option is accepted as a command
argument or environment variable, and entry is not echoed. Configuration starts
**disabled**. Other short passwords and PIN lengths are rejected with a clear
local validation message.

A PIN has a much smaller guessing space. After **five consecutive failed PIN
sign-ins**, further sign-ins are locked until you run `mobile_access.py revoke`
on the PC and choose a credential again. A successful sign-in before the limit
resets the count. The protected attempt record is written before verification;
gateway restart, time passing, or disable/enable does not clear it. Concurrent
attempts share the same limit. Missing or corrupt attempt records fail closed.
The counter is committed in place using Python buffer flush followed by
[`os.fsync`](https://docs.python.org/3/library/os.html#os.fsync), which calls the
Windows CRT `_commit` disk-flush operation. Verification starts only after the
reservation commit succeeds, and a new session requires a committed counter
reset too. Commit failures deny sign-in. An interrupted write that leaves an
invalid record requires the same local `revoke` recovery; it does not create a
fresh attempt budget. No rename is used for these counter records.
Already authenticated sessions retain their normal expiry; use `revoke` to
invalidate them too. Long passwords retain the existing shared 10/minute limit.
The certificate must contain the selected IP as a SAN, must match its key, and
must be unexpired. No HTTP fallback is provided.

After successful configuration:

```powershell
Remove-Item -LiteralPath (Join-Path $staging 'server-key.pem')
Copy-Item -LiteralPath (Join-Path $env:CAROOT 'rootCA.pem') -Destination (Join-Path $staging 'BakingMoney-Mobile-CA.crt')
Get-FileHash -LiteralPath (Join-Path $staging 'BakingMoney-Mobile-CA.crt') -Algorithm SHA256
```

The Windows directories allow only the current user and SYSTEM. The gateway
private key is protected by current-user Windows DPAPI. OpenSSL requires a file
while loading it: a temporary decrypted copy is written inside that protected
directory and deleted in `finally` immediately after loading. After a hard PC
crash, remove any `tls-*` residual file in that directory before continuing.
The PIN/password is stored as a salted PBKDF2-SHA256 verifier (600,000 iterations),
not plaintext. Sessions exist only in gateway memory. Another Windows user or a
different PC cannot decrypt the DPAPI key; reconfigure rather than restoring it.

Transfer **only** `BakingMoney-Mobile-CA.crt` to the phone, preferably by USB.
Keep `rootCA-key.pem`, `server-key.pem` and `key.dpapi` off the phone and out of
email, Git and shared folders. The CA private key can impersonate sites trusted
by that phone; keep it in the protected MobileCA directory. The mkcert command
above does not install this CA into the PC's system trust store.

## 4. Add the narrow Windows firewall rule

Run an elevated PowerShell **as the same Windows account** used for setup.
First inspect the proposed action, then create the rule:

```powershell
.\tools\mobile_access.ps1 -Action Firewall -PythonPath .\venv\Scripts\python.exe -WhatIf
.\tools\mobile_access.ps1 -Action Firewall -PythonPath .\venv\Scripts\python.exe
```

The helper checks the IP/subnet against the actual interface, requires its
profile to be Private, and requires Windows Firewall enabled with default
inbound Block. It refuses overlapping Python/port allow rules rather than
silently leaving a broad exception effective. Review any reported rules in
Windows Firewall; this helper does not delete unrelated rules. Its conflict
check is deliberately conservative, including rules on unrelated interfaces.

The helper launches the supplied Python using an isolated, stdlib-only process
image probe. A Windows venv's `python.exe` is a redirector: the rule and overlap
checks use the actual underlying interpreter image returned by Windows, rather
than `sys.executable` or the venv launcher path. `-WhatIf` shows the resolved image.
The probe does not import the app, load site packages, open a socket or restart
any service. If resolution fails, no rule is changed.

The probe also checks the actual process's Windows package identity and queries
`TokenIsAppContainer` on its primary process token using read-only `TOKEN_QUERY`
access. No package identity alone does not prove that the process lacks an
AppContainer identity. A rule whose `Program` is `Any` can still be restricted to
one Store/AppContainer
package by its `Package` SID. Such a specific package rule is excluded from the
overlap check only when the probe proves Python is both unpackaged and not an
AppContainer; those Windows app rules are left untouched. Unscoped or unknown
package filters and broad
Python/port rules remain subject to the existing conflict rejection. A missing
or invalid identity result, or a token-query failure, stops setup. Packaged or
AppContainer Python requires a separate identity-aware audit; use an unpackaged,
non-AppContainer runtime for this setup helper. An unpackaged AppContainer is
explicitly rejected rather than being granted the package-rule exemption.
Do not delete the listed Windows app rules to work around an older helper.

Some Windows 11 rules instead store an exact **package family name** (`PFN`)
while both NetSecurity's `Package` field and the older COM rule projection omit
it. For example, `Desktop App Web Viewer` can report `Program: Any`, an empty
`Package` and `LocalUser: Any`, while its stored rule contains
`PFN=Microsoft.Win32WebViewHost_cw5n1h2txyewy`. The helper requests ActiveStore
provenance with `-TracePolicyStore`. Only for a rule traced to local
`PersistentStore` does it read the exact same rule ID from the read-only
`HKLM\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules`
registry key. An unambiguous exact PFN in the observed `v2.33` record format
excludes that rule only for the already-proven unpackaged, non-AppContainer
interpreter. This adds no Windows rule-name whitelist. GPO/dynamic or unknown
origins, absent/unreadable/malformed records, other schema versions, wildcard or
duplicate PFNs and genuinely broad Python/port rules still prevent setup.
Registry values are never written, and unrelated Windows rules remain intact.
The named Windows rule's owner alone is not used as an application restriction.

References: Microsoft's [firewall rule model](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-fasp/8c008258-166d-46d4-9090-f2ffaa01be4b)
contains separate `wszPackageId` and `wszPackageFamilyName` fields;
[rule-string grammar](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-gpfas/2efe0b76-7b4a-41ff-9050-1023f8196d16)
describes the delimited registry representation;
[package identity](https://learn.microsoft.com/en-us/windows/apps/desktop/modernize/package-identity-overview)
documents exact family names and publisher IDs. The `v2.33` PFN fixture is from
read-only Windows inspection, rather than an assumption based on the rule name.

The single named rule permits TCP 8443 only for that actual Python process image,
local IP, interface and exact remote subnet, on the Private profile, with edge
traversal blocked. It prints the installed rule's filters for inspection.
It never adds Public/Domain exceptions, changes firewall profiles, opens
8080/8081, sets up router port forwarding, configures UPnP or changes the MCP
tunnel. If Windows later offers a generic "Allow Python" dialog, cancel it;
the explicit rule is sufficient. Rerun `-WhatIf` after network/firewall changes.

## 5. Trust the CA on Android and connect

On the Pixel, open Settings and search for **Install a certificate**, then choose
**CA certificate** under Security & privacy / More security settings / Encryption
& credentials (menu names vary by Android release). Choose the transferred
`BakingMoney-Mobile-CA.crt` and confirm installation with the phone's screen lock.
This is a CA certificate, not a Wi-Fi client certificate. If the file picker
disables a Downloads entry, move it to Documents and select it there. See
[Google's certificate settings help](https://support.google.com/pixelphone/answer/2844832)
and [mkcert's mobile trust notes](https://github.com/FiloSottile/mkcert#mobile-devices).

Back on the PC, in a normal console as the setup user:

```powershell
.\venv\Scripts\python.exe mobile_access.py enable
.\venv\Scripts\python.exe start.py
```

The launcher prints the verified local HTTPS address and whether it reused or
started the gateway in the background. No additional PowerShell window needs to
remain open for an automatically started gateway. Existing desktop and MCP
console windows retain their original lifetime requirements. Logging out of
Windows or shutting down the PC stops the gateway; run `start.py` again afterward.
You can still use `mobile_access.py serve` manually for foreground diagnostics;
that manual console must stay open. An already-running manual gateway is reused
without terminating it, so its original console must still stay open.

On the phone, on the same home Wi-Fi, visit
`https://192.168.10.40:8443/`, sign in, and optionally bookmark it. Check the URL
and that Chrome accepts the certificate. Do not bypass certificate warnings.
Do not install an application that requests the server or CA private key.
Mobile data/guest isolation/AP isolation may prevent access; use the intended
home Wi-Fi rather than weakening the firewall.

### Optional startup checks and failures

The mobile step runs after desktop/MCP startup work, including successful pending
tunnel-discovery paths. It never changes their exit status, stops their processes,
or restarts them. An isolated stdlib controller has a 12-second parent deadline;
an uncertain gateway start is reported without killing or retrying a process.
Repeating `start.py` checks for the existing gateway before launching another.
TCP/TLS connection establishment has a separate three-second budget because
Windows may take about two seconds to report a refused local connection. The
sign-in request/body and loopback backend probe retain their 0.75-second socket
timeouts; the controller's 12-second parent deadline is unchanged. An actual
connection refusal means no listener was found and permits the normal startup
path. A genuine connection/sign-in timeout remains unverified, produces a
specific timeout instruction and does not launch another gateway. It is never
treated as proof that the port is free or occupied. Certificate verification,
the exact leaf pin and sign-in identity checks remain mandatory.
The gateway keeps its original listener binding rules, so competing launchers
cannot create two listeners on the same configured address/port.

The controller first checks the explicit opt-in, credential/PIN-attempt metadata,
current local IP and certificate validity/SAN. It probes only the existing HTTPS
sign-in page, using TLS hostname/expiry verification and exactly the configured
leaf certificate as its trust anchor, plus an exact DER pin. It sends no PIN,
password, cookie or bearer token, creates no session, and consumes no PIN attempts.
No new public health, administrative or trading route is added. A fresh nonexistent
Work Review ID probes the loopback backend's existing `enforced-v1` read-only guard
without requesting company/portfolio/broker or active review information.

The controller and gateway use the selected venv's Python with `-E -S` and a small
Windows environment allowlist. They do not inherit tunnel/model/broker credentials
or load site startup hooks. Windows `CREATE_NO_WINDOW` keeps the gateway separate
without an extra visible console. Gateway stdout/stderr go to the null device;
the launcher displays only validated status codes and a validated private URL,
never raw subprocess errors, configuration values or captured stderr. No new
startup receipt, credential, service or log file is created.

Missing setup, a disabled opt-in, an expired/wrong certificate, inaccessible DPAPI
key, missing/corrupt PIN budget, changed local IP, occupied/unverified port or a
busy/incompatible backend produces a specific local instruction instead of
stopping desktop/MCP. A locked PIN budget remains locked; startup never rotates
credentials, re-enables access or resets attempts. Use local `revoke` deliberately
when needed, then explicitly enable again. Setup and certificate renewal remain
manual and PC-specific.

Local HTTPS readiness does **not** prove Android trust or Wi-Fi/firewall reachability.
The ready message also directs you to the same private Wi-Fi, this PC's public CA
and the restricted firewall procedure above. The launcher never installs a CA,
creates/weakens firewall rules, changes network profiles, configures a router or
enables UPnP. If only a backend update is missing, wait until evaluations are idle
before updating/restarting it. Rerunning the launcher against an already compatible,
healthy backend reuses it and does not interrupt evaluations.

The blue banner identifies read-only access. Portfolio values are the last
desktop-saved snapshot, not phone-triggered broker quotes. Company detail retains
version/scenario inspection; News Monitor and Work Review continue polling
recorded progress. Use native touch scrolling/pinch zoom in the workflow, tap
the large information buttons and expand the graph when useful. Desktop
navigation and CSS are unchanged. Portfolio rows are not cached to the phone's
localStorage; responses use no-store. Sign out after use. This does not erase
screenshots or other copies deliberately saved on the phone.

## Disable, revoke and renew

```powershell
# Immediately deny all subsequent mobile requests and revoke sessions.
# The separate gateway exits its request loop within roughly one second.
.\venv\Scripts\python.exe mobile_access.py disable
# Optional: remove only the named mobile rule in elevated PowerShell.
.\tools\mobile_access.ps1 -Action RemoveFirewall
# Lost phone/credential exposure, or PIN lockout: choose a credential again.
# Also disables access, revokes sessions and resets the new PIN's attempt budget.
.\venv\Scripts\python.exe mobile_access.py revoke
```

Revocation works while the gateway runs because it rereads the configuration
on every request. It affects all phones; there is no per-device list in v1.
An already-authorized in-flight response may finish. Enable again and run
`serve` after recreating the firewall rule if removed. Closing the gateway
console (when serving manually) also stops network access and destroys its sessions, without stopping
the app or agents. `Sign out` destroys that browser session on the server.

Existing long-password configurations remain valid without migration. To switch
one to a PIN, use `revoke`, enter the PIN twice, then `enable` and `serve`. PIN
attempt records (`pin-attempts-*.json`) remain in the protected MobileAccess
directory; old records cannot unlock or alter a newly chosen credential.
`disable` and `revoke` also prevent automatic startup on subsequent `start.py`
runs. They are the normal way to stop a gateway running without a console;
neither command stops desktop, MCP, TWS or evaluation work. Startup never enables
an opted-out gateway. After explicitly enabling it again, rerun `start.py`.

For IP/subnet changes or certificate expiry: disable, close the gateway, remove
the named firewall rule, remove only the three known files `mobile.json`,
`key.dpapi`, `server.pem` from `%LOCALAPPDATA%\BakingMoney\MobileAccess`, then
repeat certificate/configuration/firewall steps. Do not delete the whole app
directory. A new CA requires reinstalling the new CA certificate on the phone;
remove the old user CA through Android's trusted credentials settings. For
permanent removal, disable, remove the rule and remove the phone's user CA.

## Storage, backups and logs

Nothing secret goes in `.env`, the database, repository, URLs or browser storage.
Private material lives under `%LOCALAPPDATA%\BakingMoney\MobileAccess` and
`MobileCA` with user/SYSTEM ACLs. Staging keys must be deleted after import.
These directories are outside BakingMoney's ordinary portfolio/archive backup
format; `.gitignore` also excludes common mobile secret filenames. Exclude these
directories from any separately configured general-purpose backup or sync job.
Gateway request/error logging is suppressed and backend failures return generic
messages without upstream bodies, headers or configuration. Ordinary desktop
telemetry remains unchanged; sign-in never reaches that server.

## Validation and local troubleshooting

Run with temporary databases and fresh synthetic credentials/certificates only:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-mobile-test.txt
.\venv\Scripts\python.exe -m unittest -v test_start test_mobile_startup test_mobile_access test_mobile_backend test_mobile_runtime_image
.\tools\test_mobile_firewall.ps1 -PythonPath .\venv\Scripts\python.exe
$env:BAKINGMONEY_TEST_PYTHON = (Resolve-Path .\venv\Scripts\python.exe).Path
node tools/mobile_viewport_smoke.cjs
node tools/mobile_viewport_smoke.cjs --pin
```

The viewport test needs Node 22+ and Chrome (override
`BAKINGMONEY_TEST_CHROME` for a different Chromium executable). It starts an
isolated headless profile and loopback-only fake data, trusts only the fresh
test certificate's SPKI, tests 390/844/1440 widths, navigation/company/graph/News
and cleans up its own processes. It does not use a normal browser profile.
Firewall tests mock NetSecurity commands; they do not install real rules.

After eventual deployment, verify real-phone trust and Wi-Fi reachability,
installed rule filters, sign-in/sign-out and disable/revoke on the actual home
network. Physical Android trust installation and a real elevated firewall rule
cannot be certified by the synthetic tests. A running evaluation is never a
reason to restart for this check: wait until it is idle.

Certificate warnings mean wrong IP/SAN, expiry or missing phone CA; fix the
certificate. Connection refusal means gateway stopped, IP changed or firewall/
Wi-Fi isolation. A 503 means the desktop app is unavailable, busy, on an older
backend or the response exceeds the reader's 32 MiB limit; retry later at the
desktop. A new desktop route will not become accessible without an explicit
allowlist review. Existing mobile sign-in fails after a gateway restart,
disable, revoke, 8-hour expiry or changed configuration, so sign in again.

