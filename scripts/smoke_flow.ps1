<#
End-to-end check of the API against a running server.

  powershell -ExecutionPolicy Bypass -File scripts\smoke_flow.ps1
  powershell -ExecutionPolicy Bypass -File scripts\smoke_flow.ps1 -Base http://127.0.0.1:8000 -WaitSeconds 65

Creates a fresh USER and PROVIDER (random suffix) and walks through: email login,
provider rate update, recharge with a duplicate callback, session request with a time
and note, provider rejection with a suggested time, reassign, accept, start, a rate
change mid-session, one minute of billing, duplicate billing, end and the final wallet.
Billing needs one real minute to pass, so the run takes about WaitSeconds + a few seconds.
#>
param(
    [string]$Base = "http://127.0.0.1:8000",
    [int]$WaitSeconds = 65
)

$ErrorActionPreference = "Stop"
$script:fails = 0
$script:passes = 0

function Call($Method, $Path, $Body = $null, $Token = $null, $Headers = @{}) {
    $h = @{} + $Headers
    if ($Token) { $h["Authorization"] = "Bearer $Token" }
    $params = @{ Method = $Method; Uri = "$Base$Path"; Headers = $h; ContentType = "application/json"; UseBasicParsing = $true }
    if ($null -ne $Body) { $params["Body"] = ($Body | ConvertTo-Json -Depth 6) }
    try {
        $r = Invoke-WebRequest @params
        $json = if ($r.Content) { $r.Content | ConvertFrom-Json } else { $null }
        return [pscustomobject]@{ Status = [int]$r.StatusCode; Body = $json }
    } catch {
        $resp = $_.Exception.Response
        if ($null -eq $resp) { throw }
        $text = $_.ErrorDetails.Message
        $json = if ($text) { $text | ConvertFrom-Json } else { $null }
        return [pscustomobject]@{ Status = [int]$resp.StatusCode; Body = $json }
    }
}

function Check($Condition, $Message) {
    if ($Condition) { Write-Host "  PASS  $Message" -ForegroundColor Green; $script:passes++ }
    else { Write-Host "  FAIL  $Message" -ForegroundColor Red; $script:fails++ }
}

function Step($Title) { Write-Host "`n== $Title" -ForegroundColor Cyan }

function IsoIn($Days) { (Get-Date).ToUniversalTime().AddDays($Days).ToString("yyyy-MM-ddTHH:mm:ssZ") }

$sfx = Get-Random -Minimum 10000 -Maximum 99999
$uName = "user$sfx"; $uEmail = "user$sfx@example.com"; $uPass = "user-pass-$sfx"
$pName = "doc$sfx";  $pEmail = "doc$sfx@example.com";  $pPass = "doc-pass-$sfx"

Step "1. Register (email required)"
$r = Call POST "/api/auth/register/" @{ username = $uName; password = $uPass; role = "USER" }
Check ($r.Status -eq 400) "register without email is rejected (400)"
$r = Call POST "/api/auth/register/" @{ username = $uName; email = $uEmail; password = $uPass; role = "USER" }
Check ($r.Status -eq 201) "USER registered ($uName)"
$r = Call POST "/api/auth/register/" @{ username = $pName; email = $pEmail; password = $pPass; role = "PROVIDER"; per_minute_rate = "50.00" }
Check ($r.Status -eq 201) "PROVIDER registered at 50.00/min ($pName)"
$providerId = $r.Body.id

Step "2. Login with email or username"
$r = Call POST "/api/auth/token/" @{ email = $uEmail.ToUpper(); password = $uPass }
Check ($r.Status -eq 200) "user logs in with email (any case)"
$U = $r.Body.access
$r = Call POST "/api/auth/token/" @{ username = $pName; password = $pPass }
Check ($r.Status -eq 200) "provider logs in with username"
$P = $r.Body.access
$r = Call POST "/api/auth/token/" @{ email = $uEmail; password = "wrong-password" }
Check ($r.Status -eq 401) "wrong password is rejected (401)"

Step "3. Provider rate updater"
$r = Call GET "/api/providers/me/" $null $P
Check ($r.Body.per_minute_rate -eq "50.00") "provider sees own rate 50.00"
$r = Call PATCH "/api/providers/me/" @{ per_minute_rate = "60.00" } $P
Check ($r.Status -eq 200 -and $r.Body.per_minute_rate -eq "60.00") "provider changes rate to 60.00"
$r = Call PATCH "/api/providers/me/" @{ per_minute_rate = "0" } $P
Check ($r.Status -eq 400) "rate 0 is rejected (400)"
$r = Call PATCH "/api/providers/me/" @{ per_minute_rate = "10.00" } $U
Check ($r.Status -eq 403) "a USER cannot change rates (403)"
$r = Call GET "/api/providers/" $null $U
$listed = $r.Body | Where-Object { $_.username -eq $pName }
Check ($listed.per_minute_rate -eq "60.00") "user sees the new rate in the provider list"

Step "4. Recharge with a duplicate callback"
$r = Call POST "/api/wallet/recharges/" @{ amount = "1000.00" } $U
$ref = $r.Body.reference
Check ($r.Status -eq 201 -and $r.Body.status -eq "pending") "recharge initiated ($ref)"
$hook = @{ "X-Webhook-Secret" = "dev-webhook-secret" }
$r1 = Call POST "/api/wallet/recharges/callback/" @{ reference = $ref; status = "success" } $null $hook
$r2 = Call POST "/api/wallet/recharges/callback/" @{ reference = $ref; status = "success" } $null $hook
Check ($r1.Body.applied -eq $true -and $r2.Body.applied -eq $false) "first callback applied, duplicate ignored"
$r = Call GET "/api/wallet/" $null $U
Check ($r.Body.balance -eq "1000.00") "wallet credited once: 1000.00"

Step "5. Request a session with a time and note"
$wanted = IsoIn 2
$r = Call POST "/api/sessions/" @{ provider_id = $providerId; requested_start_at = $wanted; note = "Career advice, 15 minutes" } $U
Check ($r.Status -eq 201 -and $r.Body.status -eq "assigned") "session created as assigned"
$sid = $r.Body.id
$r = Call POST "/api/sessions/" @{ provider_id = $providerId; requested_start_at = "2020-01-01T10:00:00Z" } $U
Check ($r.Status -eq 400) "requested time in the past is rejected (400)"

Step "6. Provider rejects with a reason and suggested time"
$r = Call POST "/api/sessions/$sid/reject/" @{ suggested_start_at = (IsoIn 3) } $P
Check ($r.Status -eq 400) "reject without a reason is rejected (400)"
$r = Call POST "/api/sessions/$sid/reject/" @{ reason = "Not free" } $U
Check ($r.Status -eq 403) "a USER cannot reject (403)"
$suggested = IsoIn 3
$r = Call POST "/api/sessions/$sid/reject/" @{ reason = "Busy then, the next day works"; suggested_start_at = $suggested } $P
Check ($r.Status -eq 200 -and $r.Body.status -eq "unassigned" -and $null -eq $r.Body.provider) "session back to unassigned, provider removed"
$r = Call GET "/api/sessions/$sid/" $null $P
Check ($r.Status -eq 404) "rejecting provider no longer sees the session (404)"

Step "7. User reads the rejection and reassigns at the suggested time"
$r = Call GET "/api/sessions/$sid/" $null $U
$rej = $r.Body.rejections[0]
Check ($rej.reason -eq "Busy then, the next day works" -and $rej.provider.username -eq $pName) "user sees reason and who rejected"
$r = Call POST "/api/sessions/$sid/assign/" @{ provider_id = $providerId; requested_start_at = $rej.suggested_start_at } $U
Check ($r.Body.status -eq "assigned" -and $r.Body.requested_start_at -eq $rej.suggested_start_at) "reassigned at the suggested time"

Step "8. Accept and start"
$r = Call POST "/api/sessions/$sid/end/" $null $U
Check ($r.Status -eq 400 -and $r.Body.error.code -eq "invalid_transition") "ending before start returns 400 invalid_transition"
$r = Call POST "/api/sessions/$sid/accept/" $null $P
Check ($r.Body.status -eq "accepted_by_provider") "provider accepts"
$r = Call POST "/api/sessions/$sid/start/" $null $U
Check ($r.Body.status -eq "in_progress" -and $r.Body.per_minute_rate -eq "60.00") "session started at frozen rate 60.00"

Step "9. Rate change mid-session does not affect it"
$r = Call PATCH "/api/providers/me/" @{ per_minute_rate = "100.00" } $P
Check ($r.Body.per_minute_rate -eq "100.00") "provider raises rate to 100.00 during the session"

Step "10. Billing (waiting $WaitSeconds s for a full minute)"
Start-Sleep -Seconds $WaitSeconds
$r = Call POST "/api/sessions/$sid/bill/" $null $U
Check ($r.Status -eq 200 -and @($r.Body.charged_minutes).Count -ge 1) "bill charged minute(s): $($r.Body.charged_minutes -join ', ')"
Check ($r.Body.session.per_minute_rate -eq "60.00") "billed at the frozen 60.00, not 100.00"
$minutes = [int]$r.Body.session.billed_minutes
$r = Call POST "/api/sessions/$sid/bill/" $null $U
Check (@($r.Body.charged_minutes).Count -eq 0) "billing again charges nothing"

Step "11. End and check the wallet"
$r = Call POST "/api/sessions/$sid/end/" $null $U
Check ($r.Body.session.status -eq "completed" -and $r.Body.session.ended_by -eq "user") "session completed, ended_by user"
$minutes = [int]$r.Body.session.billed_minutes
$expected = "{0:N2}" -f (1000 - 60 * $minutes)
$expected = $expected -replace ",", ""
$r = Call GET "/api/wallet/" $null $U
Check ($r.Body.balance -eq $expected) "wallet = 1000 - 60 x $minutes = $expected (got $($r.Body.balance))"

Write-Host ""
if ($script:fails -eq 0) { Write-Host "ALL $($script:passes) CHECKS PASSED" -ForegroundColor Green; exit 0 }
else { Write-Host "$($script:fails) FAILED, $($script:passes) passed" -ForegroundColor Red; exit 1 }
