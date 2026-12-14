import hashlib
import json

import pytest

from haismart_extractor.cloud import (
    AC_APP_TYPE_CODES,
    ACCOUNT_REFRESH_PATH,
    DEVICE_LIST_PATH,
    DEVICE_LIST_PATH_V2,
    DEVICE_MODEL_PATH,
    LOGIN_PATH,
    PUBLIC_CONFIG_URL,
    AppCredentials,
    CloudError,
    Domains,
    HaierCloud,
    LoginResult,
    Request,
    Response,
    device_center_sign,
    device_center_sign_payload,
    encrypt_login_password,
    get_public_device_config,
    normalize_public_config,
)


class Capture:
    """Fake transport: records the request, returns a canned response. No network."""

    def __init__(self, response: Response) -> None:
        self.response = response
        self.request: Request | None = None

    async def __call__(self, req: Request) -> Response:
        self.request = req
        return self.response


# --- signing (golden: locks the recovered algorithm) --------------------------


def test_sign_payload_exact_order() -> None:
    # sign = path + stripWs(body) + appId + appKey + timestamp
    payload = device_center_sign_payload(
        "MB-UZHSH", "appkey123", "1700000000000", '{"deviceId":"D1"}', "/rcs/device/7d/query"
    )
    assert payload == "/rcs/device/7d/query" + '{"deviceId":"D1"}' + "MB-UZHSH" + "appkey123" + "1700000000000"


def test_sign_is_lowercase_sha256_hex() -> None:
    s = device_center_sign(
        "MB-UZHSH", "appkey123", "1700000000000", '{"deviceId":"D1"}', "/rcs/device/7d/query"
    )
    expected = hashlib.sha256(
        ("/rcs/device/7d/query" + '{"deviceId":"D1"}' + "MB-UZHSH" + "appkey123" + "1700000000000").encode()
    ).hexdigest()
    assert s == expected
    assert len(s) == 64 and s == s.lower()


def test_body_whitespace_stripped_for_sign() -> None:
    assert device_center_sign_payload("a", "k", "1", '{ "x": 1 }', "/p") == "/p" + '{"x":1}' + "a" + "k" + "1"


def test_appkey_trimmed_and_dequoted() -> None:
    # appKey is .trim()'d and has '"' removed before hashing.
    assert device_center_sign_payload("a", ' "k" ', "1", "{}", "/p") == "/p{}ak1"


# --- request pipeline ---------------------------------------------------------


async def test_device_center_request_pipeline() -> None:
    creds = AppCredentials(app_id="MB-UZHSH", app_key="secretKey!!", client_id="CID123")
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {}})))
    cloud = HaierCloud(creds, access_token="TOKEN", transport=cap)

    out = await cloud.get_device_7d("DEV1")

    req = cap.request
    assert req is not None
    assert req.method == "POST"
    assert req.url == "https://uws-sgp.haieriot.net/rcs/device/7d/query"
    assert req.body == '{"deviceId":"DEV1"}'  # compact JSON
    h = req.headers
    assert h["appId"] == "MB-UZHSH"
    assert h["appVersion"] == "5.5.0"
    assert h["apiVersion"] == "v1"
    assert h["clientId"] == "CID123"
    assert h["accessToken"] == "TOKEN"
    assert h["sequenceId"] == h["timestamp"] + "000010"
    assert h["language"] == "en-us" and h["timezone"] == "8"
    assert h["zoneInfo"] == "0"  # default; account/refreshToken needs a real value
    assert h["Content-Type"] == "application/json;charset=UTF-8"
    # sign is internally consistent with the recovered formula
    assert h["sign"] == device_center_sign(
        "MB-UZHSH", "secretKey!!", h["timestamp"], req.body, "/rcs/device/7d/query"
    )
    assert out["retCode"] == "00000"


async def test_non_200_raises_cloud_error() -> None:
    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=Capture(Response(401, "denied")))
    with pytest.raises(CloudError):
        await cloud.get_device_7d("D")


@pytest.mark.parametrize(("status", "unreachable"), [
    (500, True), (503, True), (408, True), (429, True), (401, False), (403, False), (404, False),
])
async def test_an_http_error_carries_its_status_and_only_an_outage_is_unreachable(
    status: int, unreachable: bool
) -> None:
    """A server error is Haier failing to answer; a 4xx is Haier answering. Only the first may be
    retried quietly -- the second, like a non-zero retCode, is a refusal."""
    from haismart_extractor.cloud import CloudHTTPError, cloud_unreachable

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=Capture(Response(status, "x")))
    with pytest.raises(CloudHTTPError) as caught:
        await cloud.refresh_token("RT")
    assert caught.value.status == status
    assert isinstance(caught.value, CloudError)          # every `except CloudError` still catches it
    assert cloud_unreachable(caught.value) is unreachable


def test_what_counts_as_unreachable() -> None:
    from haismart_extractor.cloud import CloudConnectionError, cloud_unreachable

    assert cloud_unreachable(CloudConnectionError("could not connect"))
    assert cloud_unreachable(TimeoutError())
    assert not cloud_unreachable(CloudError("refreshToken -> retCode 30003: Authorization exception"))
    assert not cloud_unreachable(None)


async def test_refresh_token_pipeline_and_parse() -> None:
    # canned response mirrors the live  shape (accountToken rotates; refreshToken reused)
    resp_json = json.dumps({
        "retCode": "00000", "retInfo": "Operation succeeded",
        "data": {"accountToken": "2_NEWACCESS", "refreshToken": "2_RT", "expiresIn": "863999",
                 "uhomeUserId": "375071370301804544", "scope": "users.admin", "tokenType": "bearer"},
    })
    cap = Capture(Response(200, resp_json))
    creds = AppCredentials(app_id="MB-UZHSH", app_key="secretKey!!", client_id="8E57TERMINAL")
    cloud = HaierCloud(creds, access_token="OLD", zone_info="66", transport=cap)

    result = await cloud.refresh_token("2_RT")

    req = cap.request
    assert req.method == "POST"
    assert req.url == "https://uhome-sgp.haieriot.net/uplussea/accounts/v1/user/refreshToken"
    assert req.body == '{"refreshToken":"2_RT"}'          # compact, single field
    assert req.headers["zoneInfo"] == "66"                 # the piece that fixes retCode 30003
    assert req.headers["clientId"] == "8E57TERMINAL"       # per-install terminal id
    assert req.headers["sign"] == device_center_sign(
        "MB-UZHSH", "secretKey!!", req.headers["timestamp"], req.body,
        "/uplussea/accounts/v1/user/refreshToken",
    )
    # parsed result + the client's access token is refreshed in place
    assert result.access_token == "2_NEWACCESS"
    assert result.refresh_token == "2_RT" and result.expires_in == 863999
    assert cloud.access_token == "2_NEWACCESS"


async def test_refresh_token_bad_retcode_raises() -> None:
    cap = Capture(Response(200, json.dumps({"retCode": "30003", "retInfo": "Authorization exception"})))
    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=cap)
    with pytest.raises(CloudError):
        await cloud.refresh_token("2_RT")


async def test_get_digital_model_parses_stringified_detailinfo() -> None:
    # the model comes back as a stringified JSON under detailInfo[deviceId]
    import json as _json
    model = {"attributes": [{"name": "operationMode", "valueRange": {"type": "LIST"}}]}
    resp = _json.dumps({"retCode": "00000", "detailInfo": {"DEV1": _json.dumps(model)}})
    cap = Capture(Response(200, resp))
    cloud = HaierCloud(AppCredentials("a", "k", "CID"), "TOKEN", transport=cap)

    out = await cloud.get_digital_model("DEV1")

    assert cap.request.method == "POST"
    assert cap.request.url == "https://uws-sgp.haieriot.net/shadow/v1/devdigitalmodels"
    assert cap.request.body == '{"deviceInfoList":[{"deviceId":"DEV1"}]}'
    assert out == model  # parsed dict, ready for profile_from_device_config


async def test_list_devices_v2_parses_account_devices() -> None:
    # mirrors the live device-list shape: baseInfo.{deviceId,deviceName,deviceType,wifiType,isOnline}
    resp = json.dumps({"retCode": "00000", "data": {"deviceInfos": [
        {"baseInfo": {"deviceId": "ACB722AABBCC", "deviceName": "Downstairs",
                      "deviceType": "0201203a", "wifiType": "200861UPLUS", "isOnline": True}},
        {"baseInfo": {"deviceId": "ACB722DDEEFF", "deviceName": "Upstairs",
                      "deviceType": "0201203a", "wifiType": "200861UPLUS", "isOnline": False}},
    ]}})
    cap = Capture(Response(200, resp))
    cloud = HaierCloud(AppCredentials("a", "k", "CID"), "TOKEN", transport=cap)

    devices = await cloud.list_devices_v2()

    assert cap.request.method == "GET"
    assert cap.request.url == "https://uhome-sgp.haieriot.net/uplussea/devices/v2/user/devices"
    assert [d.device_id for d in devices] == ["ACB722AABBCC", "ACB722DDEEFF"]
    assert devices[0].name == "Downstairs" and devices[0].online is True
    assert devices[0].device_type == "0201203a" and devices[0].uplus_id == "200861UPLUS"
    assert devices[1].online is False


def test_strip_signed_config() -> None:
    from haismart_extractor.cloud import strip_signed_config
    body = '{"attributes":[{"name":"onOffStatus"}]}'
    assert strip_signed_config("a" * 64 + body) == {"attributes": [{"name": "onOffStatus"}]}  # signed
    assert strip_signed_config(body) == {"attributes": [{"name": "onOffStatus"}]}              # bare


async def test_get_device_config_looks_the_file_up_then_downloads_it() -> None:
    """A device model is not fetched by name: the resource service is asked for it and answers with
    a URL carrying a build stamp no caller could construct, plus the file's MD5."""
    signed = "a" * 64 + json.dumps({
        "attributes": [{"name": "operationMode", "writable": True}],
        "modifiers": [{"trigger": {}, "actions": []}],
    })
    listing = json.dumps({"retCode": "00000", "data": {"resources": [{
        "name": "HSU-24VRRA03TF@2008610",
        "resUrl": "https://cdn/constraintfile/HSU-24VRRA03TF@2008610_20231016061617347.signed.json",
        "resVersion": "2.0.1",
        "md5": hashlib.md5(signed.encode()).hexdigest(),
    }]}})

    seen: list[Request] = []

    async def transport(request: Request) -> Response:
        seen.append(request)
        return Response(200, listing if request.method == "POST" else signed)

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=transport)
    cfg = await cloud.get_device_config("HSU-24VRRA03TF", "2008610", prod_no="AAC1UKZ01")

    assert seen[0].method == "POST"
    assert seen[0].url.endswith("/uplussea/resources/v1/conf/list")
    # model and typeId are both required -- the lookup returns nothing for either on its own
    assert json.loads(seen[0].body)["model"] == "HSU-24VRRA03TF"
    assert json.loads(seen[0].body)["typeId"] == "2008610"
    assert seen[1].method == "GET" and seen[1].url.endswith("_20231016061617347.signed.json")
    # and it returns the sections the device shadow does not carry
    assert cfg["modifiers"] and cfg["attributes"][0]["name"] == "operationMode"


async def test_get_device_config_picks_the_right_device_out_of_the_listing() -> None:
    """The listing is scoped to the account, not to the request.

    It answers with the configs published for the caller's own devices and reports success whatever
    model and typeId are sent, so an account with two air conditioners gets both back. Taking the
    first would hand one device the other's rulebook -- its modifiers would make the wrong entities
    unavailable and its alarms would name the wrong faults. The uPlusId decides, and the model
    number is not required to match: a sticker may read `HSU-24HFAB/013WUSDC(W)-T3` where the
    service says `HSU-24HFAB`.
    """
    signed = "a" * 64 + json.dumps({"attributes": [{"name": "wanted"}]})
    other = "a" * 64 + json.dumps({"attributes": [{"name": "the other AC"}]})
    listing = json.dumps({"retCode": "00000", "data": {"resources": [
        {"name": "SOME-OTHER-AC@1111", "resUrl": "https://cdn/other.signed.json",
         "md5": hashlib.md5(other.encode()).hexdigest()},
        {"name": "HSU-24HFAB@2222", "resUrl": "https://cdn/wanted.signed.json",
         "md5": hashlib.md5(signed.encode()).hexdigest()},
    ]}})

    async def transport(request: Request) -> Response:
        if request.method == "POST":
            return Response(200, listing)
        return Response(200, signed if "wanted" in request.url else other)

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=transport)
    cfg = await cloud.get_device_config("HSU-24HFAB/013WUSDC(W)-T3", "2222")
    assert cfg["attributes"][0]["name"] == "wanted"


async def test_get_device_config_refuses_a_model_the_account_does_not_have() -> None:
    """A device not in the listing must raise, not return whatever the account does have.

    Success is reported for any arguments, so a served-looking answer is not evidence the requested
    model was found. No rules at all locks nothing, which is the safe direction; another device's
    rules are not recoverable from once they are stored against this one.
    """
    listing = json.dumps({"retCode": "00000", "data": {"resources": [
        {"name": "SOME-OTHER-AC@1111", "resUrl": "https://cdn/other.signed.json"},
    ]}})

    async def transport(request: Request) -> Response:
        return Response(200, listing)

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=transport)
    with pytest.raises(CloudError, match="SOME-OTHER-AC@1111"):
        await cloud.get_device_config("HS-25VRB03", "9999")


async def test_get_device_config_refuses_a_download_that_fails_its_md5() -> None:
    """The listing publishes the file's MD5, so a truncated or swapped download is caught here
    rather than surfacing later as a model that parses but is not this device's."""
    listing = json.dumps({"retCode": "00000", "data": {"resources": [{
        "name": "M@U", "resUrl": "https://cdn/x.signed.json", "md5": "0" * 32,
    }]}})

    async def transport(request: Request) -> Response:
        return Response(200, listing if request.method == "POST" else "a" * 64 + "{}")

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=transport)
    with pytest.raises(CloudError, match="MD5"):
        await cloud.get_device_config("M", "U")


async def test_list_user_devices_uses_confirmed_path() -> None:
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": []})))
    cloud = HaierCloud(AppCredentials("MB-UZHSH", "k", "c"), "T", transport=cap)
    await cloud.list_user_devices()
    assert cap.request is not None
    assert cap.request.url == f"https://uhome-sgp.haieriot.net{DEVICE_LIST_PATH}"
    assert cap.request.body == "{}"
    assert cap.request.headers["accessToken"] == "T"


async def test_get_device_model_posts_deviceid_and_signs() -> None:
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {}})))
    cloud = HaierCloud(AppCredentials("MB-UZHSH", "secret", "c"), "T", transport=cap)
    await cloud.get_device_model("DEV9")
    req = cap.request
    assert req is not None
    assert req.url == f"https://uhome-sgp.haieriot.net{DEVICE_MODEL_PATH}"
    assert req.body == '{"deviceId":"DEV9"}'
    assert req.headers["sign"] == device_center_sign(
        "MB-UZHSH", "secret", req.headers["timestamp"], req.body, DEVICE_MODEL_PATH
    )


# The refresh contract is covered by `test_refresh_token_pipeline_and_parse` above:
# uhome host, device-center-signed, body = {refreshToken}.


# --- email/password login ----
# The real SE-Asia H5 login: hybrid AES+RSA. A 16-digit key encrypts the password (AES-128-CBC, key==iv),
# and the key is RSA-wrapped into `sesame`. Endpoint uhome-sea.haieriot.net/uplussea/accounts/v2/login.


def test_encrypt_login_password_hybrid_scheme() -> None:
    import base64

    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.padding import PKCS7

    key = "1234567890123456"  # 16 digits; pinned for determinism
    pw_field, sesame = encrypt_login_password("password123", key=key)
    # password = AES-128-CBC/PKCS7 with key == iv == the 16 digit bytes
    kb = key.encode()
    ct = base64.b64decode(pw_field)
    dec = Cipher(algorithms.AES(kb), modes.CBC(kb)).decryptor()
    unp = PKCS7(128).unpadder()
    assert unp.update(dec.update(ct) + dec.finalize()) + unp.finalize() == b"password123"
    # sesame = RSA-1024 ciphertext of the key -> 128 bytes, base64
    assert len(base64.b64decode(sesame)) == 128
    # random key each call (non-deterministic) when key is not pinned
    assert encrypt_login_password("x")[0] != encrypt_login_password("x")[0]


async def test_login_request_shape_and_parse() -> None:
    creds = AppCredentials(app_id="MB-SHEYJDNYB-0001", app_key="appkey", client_id="ignored")
    # real SEA response shape: tokens under data.tokenInfo
    resp = {
        "retCode": "00000",
        "data": {"tokenInfo": {
            "accountToken": "2_uhomeAccess", "uhomeAccessToken": "2_uhomeAccess",
            "refreshToken": "2_refreshDurable", "uhomeUserId": "100000000000000001",
            "expiresIn": "863849", "zoneInfo": "66",
        }},
    }
    cap = Capture(Response(200, json.dumps(resp)))
    client, result = await HaierCloud.login(
        creds, "me@example.com", "hunter2", client_id="ABC123", zone_info="66", transport=cap
    )
    req = cap.request
    assert req is not None
    assert req.url == "https://uhome-sea.haieriot.net" + LOGIN_PATH  # the SEA login host
    body = json.loads(req.body)
    assert body["username"] == "me@example.com"     # username field carries the email
    assert "hunter2" not in req.body                # password is encrypted
    assert len(__import__("base64").b64decode(body["sesame"])) == 128  # RSA-wrapped key
    assert req.headers["zoneInfo"] == "66"          # the country/region zone that routes account lookup
    ts = req.headers["timestamp"]
    assert req.headers["sign"] == device_center_sign(
        "MB-SHEYJDNYB-0001", "appkey", ts, req.body, LOGIN_PATH
    )
    assert req.headers["clientId"] == "ABC123"      # we chose the terminal the token is bound to
    assert isinstance(result, LoginResult)
    assert result.access_token == "2_uhomeAccess"
    assert result.refresh_token == "2_refreshDurable"
    assert result.uhome_user_id == "100000000000000001"
    assert client.access_token == "2_uhomeAccess"


async def test_login_generates_uppercase_clientid_when_unset() -> None:
    resp = {"data": {"tokenInfo": {"uhomeAccessToken": "2_x", "refreshToken": "2_y"}}}
    cap = Capture(Response(200, json.dumps(resp)))
    _client, result = await HaierCloud.login(
        AppCredentials("a", "k", "c"), "u@e.com", "pw", transport=cap
    )
    assert len(result.client_id) == 32 and result.client_id == result.client_id.upper()
    assert all(ch in "0123456789ABCDEF" for ch in result.client_id)


async def test_login_bad_retcode_raises() -> None:
    cap = Capture(Response(200, json.dumps({"retCode": "30032", "retInfo": "Account is not registered"})))
    with pytest.raises(CloudError, match="30032"):
        await HaierCloud.login(AppCredentials("a", "k", "c"), "u@e.com", "pw", transport=cap)


async def test_login_no_tokens_raises() -> None:
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {}}})))
    with pytest.raises(CloudError, match="no tokens"):
        await HaierCloud.login(AppCredentials("a", "k", "c"), "u@e.com", "pw", transport=cap)


async def test_login_custom_login_host() -> None:
    resp = {"data": {"tokenInfo": {"uhomeAccessToken": "2_A", "refreshToken": "2_R"}}}
    cap = Capture(Response(200, json.dumps(resp)))
    await HaierCloud.login(
        AppCredentials("a", "k", "c"), "u@e.com", "pw",
        domains=Domains(login="uhome-sea-yanshou.haieriot.net"), transport=cap,
    )
    assert cap.request is not None
    assert cap.request.url.startswith("https://uhome-sea-yanshou.haieriot.net/")


# --- HTTP transport plumbing (the event-loop-safety contract) ------------------


async def test_httpx_transport_wraps_a_caller_supplied_client() -> None:
    """A host with its own httpx client (Home Assistant) plugs it in here, so this library never
    constructs one — building a client loads the CA bundle from disk, which blocks the event loop."""
    from haismart_extractor.cloud import HTTP_TIMEOUT, httpx_transport

    class FakeClient:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def request(self, method, url, *, headers, content, timeout):
            self.calls.append(
                {"method": method, "url": url, "headers": headers,
                 "content": content, "timeout": timeout}
            )
            return type("R", (), {"status_code": 207, "text": '{"ok":1}'})

    client = FakeClient()
    resp = await httpx_transport(client)(
        Request("POST", "https://example.test/p", {"h": "v"}, '{"a":1}')
    )
    assert (resp.status, resp.json()) == (207, {"ok": 1})
    assert client.calls == [{
        "method": "POST", "url": "https://example.test/p", "headers": {"h": "v"},
        "content": b'{"a":1}', "timeout": HTTP_TIMEOUT,
    }]


async def test_httpx_transport_reports_a_failed_request_as_a_cloud_error() -> None:
    """httpx's exceptions descend from ``Exception`` directly -- ``ConnectError`` is not an
    ``OSError``, ``ReadTimeout`` is not a ``TimeoutError`` -- so untranslated, a refused connection,
    a DNS failure or a timeout passes every ``except CloudError`` in the callers. The transport is
    the one place that knows it is speaking httpx, so it is where they are translated: the class
    name and the host are in the message, the original is the cause."""
    import httpx

    from haismart_extractor.cloud import httpx_transport

    class FailingClient:
        def __init__(self, err: Exception) -> None:
            self.err = err

        async def request(self, *args, **kwargs):
            raise self.err

    for err in (
        httpx.ConnectError("[Errno -2] Name or service not known"),
        httpx.ReadTimeout("timed out"),
        httpx.InvalidURL("not a URL"),
    ):
        with pytest.raises(CloudError, match=type(err).__name__) as caught:
            await httpx_transport(FailingClient(err))(
                Request("GET", "https://catalogue.test/file.json", {}, "")
            )
        assert caught.value.__cause__ is err
        assert "catalogue.test" in str(caught.value)


async def test_default_client_is_built_off_the_event_loop_and_reused() -> None:
    """Regression: the default transport must not construct its httpx client on the event loop
    (HA reports that as a blocking `load_verify_locations` call). It builds it in an executor
    thread, once per loop."""
    import threading
    from unittest.mock import patch

    import haismart_extractor.cloud as cloud_mod

    built_on: list[str] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            built_on.append(threading.current_thread().name)

    cloud_mod._CLIENTS.clear()
    with patch("httpx.AsyncClient", FakeAsyncClient):
        first = await cloud_mod._async_default_client()
        second = await cloud_mod._async_default_client()

    assert first is second                      # one shared client per loop, not one per request
    assert len(built_on) == 1
    assert built_on[0] != threading.current_thread().name   # i.e. a worker thread, not the loop
    cloud_mod._CLIENTS.clear()


async def test_public_device_config_needs_no_account_and_renames_its_sections() -> None:
    """The same model, published a second way: a catalogue keyed on product code and open to anyone.

    `get_device_config` can only answer for the caller's own devices, so an install with no cloud
    credentials -- and a bug report about hardware nobody here owns -- gets nothing from it. This
    route answers for any product code with no token at all. It publishes an older spelling of the
    same sections, which is renamed on the way in so nothing downstream has to know there are two.
    """
    signed = "b" * 64 + json.dumps({
        "basicInfo": {"uPlusId": "2008610800820324"},
        "property": [{"name": "operationMode", "invisible": False}],
        "logicLimit": [{"priority": 4, "action": [{"name": "targetTemperature", "writable": False}],
                        "trigger": {"relation": "AND", "invalidCode": "50009",
                                    "condition": [{"name": "operationMode", "value": ["6"]}]}}],
        "logicPatch": [{"actionType": "APPEND",
                        "action": [{"operation": "grSetDAC",
                                    "param": [{"name": "muteStatus", "value": "false"}]}],
                        "trigger": {"relation": "AND", "requestParam": {"property": [
                            {"name": "operationMode",
                             "variants": {"enumList": [{"stdValue": "2"}]}}]}}}],
        "invalidInfo": [{"code": "50009", "description": "fan-only"}],
        "alarm": [{"name": "F1", "description": "a fault"}],
    })
    listing = json.dumps({"retCode": "00000", "retInfo": "ok", "data": {
        "version": "3.0.1",
        "url": "https://resource/constraintfile/AAD180E00_20250217172728982.json",
        "md5": hashlib.md5(signed.encode()).hexdigest(),
    }})
    seen: list[Request] = []

    async def transport(request: Request) -> Response:
        seen.append(request)
        return Response(200, listing if request.method == "POST" else signed)

    cfg = await get_public_device_config("AAD180E00", transport=transport)

    # the whole request is the product code -- no token, no appId, nothing account-shaped
    assert seen[0].method == "POST" and seen[0].url == PUBLIC_CONFIG_URL
    assert json.loads(seen[0].body) == {"productCode": "AAD180E00"}
    assert "accessToken" not in seen[0].headers and "sign" not in seen[0].headers
    assert seen[1].method == "GET"
    # the sections that ARE carried arrive under the names every consumer here already speaks
    assert cfg["attributes"][0]["name"] == "operationMode"
    assert cfg["baseInfo"]["uPlusId"] == "2008610800820324"
    assert cfg["alarms"][0]["desc"] == "a fault"      # description -> desc, renamed in place
    # ...and the old spellings are gone, so nothing reads both
    for gone in ("property", "alarm", "basicInfo"):
        assert gone not in cfg

    # ★ The rule sections are ADAPTED, not merely renamed: their inner shape differs from the
    # account-scoped model's, and carrying them across unchanged would yield rules that match
    # nothing. The catalogue is the ONLY source of these for a device nobody here owns.
    assert cfg["modifiers"] == [{
        "priority": 4,
        "trigger": {"operator": "AND", "conditions": {"operationMode": ["6"]}},
        "actions": [{"name": "targetTemperature", "writable": False}],
        "invalid_code": "50009",
    }]
    assert cfg["constraints"] == [{
        "pendingCondition": {"operator": "AND", "commands": {"operationMode": ["2"]}},
        "additionalCommands": {"mergeType": "APPEND",
                               "commands": [{"name": "muteStatus", "value": "false"}]},
    }]
    assert cfg["invalid_reasons"] == {"50009": "fan-only"}
    # the catalogue spellings do not survive, so nothing reads both
    for gone in ("logicLimit", "logicPatch", "invalidInfo"):
        assert gone not in cfg


def test_a_lock_reason_is_read_under_either_of_its_two_spellings() -> None:
    """The catalogue serialises one `invalidInfo` record two ways, and reading one spelling loses
    every reason the other kind of product publishes.

    Measured on the published corpus: `code`/`description` on 1,423 products and `name`/`desc` on the
    28 that arrive in the other serialisation. Reading only the first left **21 products with an
    empty mapping** — 189 sentences, every lock explanation they have — and an empty section looks
    exactly like a product that declares no reasons at all (METHOD.md Rule 28).
    """
    both = normalize_public_config({
        "invalidInfo": [
            {"code": "50009", "description": "fan-only"},          # the common spelling
            {"name": "3", "desc": "cannot change the fan speed"},   # the other serialisation's
        ]
    })
    assert both["invalid_reasons"] == {
        "50009": "fan-only",
        "3": "cannot change the fan speed",
    }


def test_reason_code_zero_survives_because_zero_is_a_real_code() -> None:
    """`0` means "cannot operate while the unit reports a fault". A truthiness test on the code
    drops it, and the user is then shown a locked control with no reason."""
    cfg = normalize_public_config({"invalidInfo": [{"code": "0", "description": "faulted"},
                                                   {"name": 0, "desc": "faulted too"}]})
    assert cfg["invalid_reasons"]["0"] == "faulted too"


def test_a_reason_missing_its_sentence_is_skipped_not_half_carried() -> None:
    """A reason exists to be displayed; a code with no text must never reach a user."""
    cfg = normalize_public_config({"invalidInfo": [
        {"code": "1"}, {"description": "no code"}, {"code": "2", "description": ""},
        {"code": "3", "description": "kept"},
    ]})
    assert cfg["invalid_reasons"] == {"3": "kept"}


async def test_public_device_config_refuses_an_unknown_product_code() -> None:
    """The catalogue reports success with an empty URL for a code it has never heard of, so a
    successful call is not enough to go on."""
    async def transport(request: Request) -> Response:
        return Response(200, json.dumps({"retCode": "00000", "data": {"url": ""}}))

    with pytest.raises(CloudError, match="no published model"):
        await get_public_device_config("NOSUCHCODE", transport=transport)


async def test_public_device_config_checks_the_published_md5() -> None:
    """The catalogue publishes the file's MD5, so a truncated or swapped download is caught here."""
    listing = json.dumps({"retCode": "00000", "data": {"url": "https://x/f.json", "md5": "0" * 32}})

    async def transport(request: Request) -> Response:
        return Response(200, listing if request.method == "POST" else "c" * 64 + "{}")

    with pytest.raises(CloudError, match="MD5"):
        await get_public_device_config("AAD180E00", transport=transport)


def test_public_config_carries_no_wire_positions() -> None:
    """It is the semantic model, never the byte map -- worth asserting, because the two are easy to
    conflate and a position taken from the wrong place decodes plausibly and wrongly."""
    cfg = normalize_public_config({
        "property": [{"name": "operationMode", "valueRange": {}}],
        "alarm": [], "logicLimit": [], "logicPatch": [],
    })
    for attr in cfg["attributes"]:
        assert not {"startWord", "startBit", "length"} & set(attr)


def test_adapted_rules_read_the_reason_code_from_either_place() -> None:
    """A catalogue rule states its reason code on the trigger OR on each condition, not one or the
    other. Reading only one place produced rules that locked correctly and explained nothing."""
    from haismart_extractor.cloud import _adapt_logic_limit

    on_trigger = _adapt_logic_limit([{
        "priority": 4, "action": [{"name": "targetTemperature", "writable": False}],
        "trigger": {"relation": "AND", "invalidCode": "50009",
                    "condition": [{"name": "operationMode", "value": ["6"]}]},
    }])
    on_condition = _adapt_logic_limit([{
        "priority": 0, "action": [{"name": "rapidMode", "writable": False}],
        "trigger": {"relation": "OR",
                    "condition": [{"name": "onOffStatus", "value": ["false"],
                                   "invalidCode": "50002"}]},
    }])
    assert on_trigger[0]["invalid_code"] == "50009"
    assert on_condition[0]["invalid_code"] == "50002"
    # the OR relation survives -- it decides whether one condition or all of them must hold
    assert on_condition[0]["trigger"]["operator"] == "OR"


def test_adapted_rules_carry_the_alarm_lockout() -> None:
    """The highest-value rule is keyed on faults, not on a state, and it is shaped differently."""
    from haismart_extractor.cloud import _adapt_logic_limit

    out = _adapt_logic_limit([{
        "priority": 1, "action": [{"name": "operationMode", "writable": False}],
        "trigger": {"relation": "OR", "alarm": [{"name": "indoorFanErr", "invalidCode": "50001"},
                                                {"name": "outdoorFanErr", "invalidCode": "50001"}]},
    }])
    assert out[0]["trigger"]["alarms"] == ["indoorFanErr", "outdoorFanErr"]
    assert out[0]["invalid_code"] == "50001"


def test_adapted_rules_drop_anything_that_would_match_nothing() -> None:
    """A rule with no effects, or no trigger, is not carried -- a half-adapted rule that silently
    never fires is worse than an absent one."""
    from haismart_extractor.cloud import _adapt_logic_limit, _adapt_logic_patch

    assert _adapt_logic_limit([{"trigger": {}, "action": []}]) == []
    assert _adapt_logic_limit([{"trigger": {"condition": [{"name": "x", "value": ["1"]}]},
                                "action": []}]) == []
    assert _adapt_logic_patch([{"actionType": "APPEND", "action": [], "trigger": {}}]) == []
    # ...and a trigger whose values cannot be expressed drops the rule rather than shipping it with
    # an empty value list. `pendingCondition.commands` holds exact values, so a STEP-valued trigger
    # (a range) has nowhere to go; enumerating it would be a guess about which values were meant.
    assert _adapt_logic_patch([{
        "actionType": "APPEND",
        "action": [{"param": [{"name": "muteStatus", "value": "false"}]}],
        "trigger": {"relation": "AND", "requestParam": {"property": [
            {"name": "targetTemperature",
             "variants": {"intStep": {"minValue": "16", "maxValue": "30", "step": "1"}}}]}},
    }]) == []


def test_a_boolean_trigger_keeps_the_values_it_was_published_with() -> None:
    """A co-command rule triggered by a BOOLEAN condition must carry that boolean's values.

    The catalogue spells a trigger's permitted values with whichever variant kind the attribute
    uses: ``enumList`` for an enum, ``boolList`` for a bool. Reading only ``enumList`` leaves a bool
    trigger with an **empty** list -- a set of accepted values with nothing in it, which no pending
    value can be a member of. The rule then exists, parses, validates, and never fires; 3,139 of the
    8,239 published rules across 847 products were in that state until 2026-08-25. Two rules that
    differ ONLY in the boolean's value (power on vs power off, each with its own follow-up commands)
    also collapse into indistinguishable twins.
    """
    from haismart_extractor.cloud import _adapt_logic_patch

    def rule(std_value: str) -> dict:
        return {"actionType": "PREPEND",
                "action": [{"operation": "grSetDAC",
                            "param": [{"name": "selfCleaningStatus", "value": "false"}]}],
                "trigger": {"relation": "OR", "requestParam": {"property": [
                    {"name": "onOffStatus", "dataType": "bool",
                     "variants": {"boolList": [{"stdValue": std_value,
                                                "description": "x"}]}}]}}}

    off, on = _adapt_logic_patch([rule("false")]), _adapt_logic_patch([rule("true")])
    assert off[0]["pendingCondition"]["commands"] == {"onOffStatus": ["false"]}
    assert on[0]["pendingCondition"]["commands"] == {"onOffStatus": ["true"]}
    # the point of the previous two lines: the rules must not be indistinguishable
    assert off[0]["pendingCondition"] != on[0]["pendingCondition"]

    # What an empty list would have cost is asserted where the engine lives:
    # haismart-hrdp's test_profiles.py::test_a_condition_with_no_values_can_never_fire


async def test_search_products_sends_the_paging_parameters_and_reads_the_rows() -> None:
    """The only route from a model number to a product code.

    A bug report names a model (``HSU-24VRRA03TF``); the open rules catalogue is keyed on product
    code (``AAC1UKZ01``). Nothing local joins the two, so without this call an unfamiliar unit's
    published model stays out of reach.

    One request, not a sweep: what is checked is that ``count`` is clamped to the server's page
    limit, that blank filters are dropped rather than sent empty, and that a row is read back.
    Walking every page is the caller's job and is not exercised here.
    """
    seen: list[dict] = []

    async def transport(req: Request) -> Response:
        seen.append(json.loads(req.body))
        return Response(200, json.dumps({"retCode": "00000", "data": {
            "brands": [{"brand": "Haier", "brandCode": "B011"}],
            "prodInfos": [{"prodNo": "AAC1UKZ01", "model": "HSU-24VRRA03TF",
                           "appTypeCode": "A177", "appTypeName": "Wall Mounted"}],
        }}))

    cloud = HaierCloud(
        AppCredentials(app_id="a", app_key="k", client_id="C" * 32),
        "token",
        transport=transport,
    )
    data = (await cloud.search_products(index=40, count=999, app_type_code="A177"))["data"]

    assert data["prodInfos"][0]["prodNo"] == "AAC1UKZ01"
    assert seen[0] == {"index": 40, "count": 20, "appTypeCode": "A177"}   # capped, and no blanks


# --- the product catalogue is REGION-scoped -----------------------------------------


async def test_ac_product_catalogue_is_parsed_and_paged() -> None:
    """Rows come from `data.prodInfos`, and a full appliance type is paged, not truncated.

    Reading a different key made a first sweep report zero products for models that were there, so
    this pins the shape as well as the paging.
    """
    def page(rows: list[dict]) -> str:
        return json.dumps({"retCode": "00000", "data": {"prodInfos": rows, "brands": []}})

    first = [{"prodNo": f"AAA{n:05d}", "model": f"HSU-{n}", "appTypeCode": "A120",
              "appTypeName": "Central", "brand": "Haier"} for n in range(20)]
    second = [{"prodNo": "AACVX7E00", "model": "HSU-24HFAB/013WUSDC(W)-T3",
               "appTypeCode": "A120", "appTypeName": "Central", "brand": "Haier"}]
    bodies = [page(first), page(second)] + [page([])] * 6
    seen: list[Request] = []

    async def transport(request: Request) -> Response:
        seen.append(request)
        return Response(200, bodies[len(seen) - 1])

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", zone_info="92", transport=transport)
    rows = await cloud.list_ac_products()

    assert len(rows) == 21                       # the full page plus the next one
    assert rows[-1].product_code == "AACVX7E00"
    assert rows[-1].model == "HSU-24HFAB/013WUSDC(W)-T3"
    # a full page is followed up; a short one ends that appliance type
    assert json.loads(seen[0].body)["index"] == 0
    assert json.loads(seen[1].body)["index"] == 20
    # ...and the region the account registered with travels with every request -- as a header, on
    # every device-center call -- because it is what decides which products the catalogue answers
    # with at all
    assert all(r.headers["zoneInfo"] == "92" for r in seen)


async def test_catalogue_search_passes_the_model_number_as_keys() -> None:
    """The server's own keyword search matches model numbers; product codes return nothing."""
    seen: list[Request] = []

    async def transport(request: Request) -> Response:
        seen.append(request)
        return Response(200, json.dumps({"retCode": "00000", "data": {"prodInfos": []}}))

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", zone_info="66", transport=transport)
    await cloud.list_ac_products(model="HSU-24HFAB")

    assert json.loads(seen[0].body)["keys"] == "HSU-24HFAB"
    assert seen[0].headers["zoneInfo"] == "66"


# --- the catalogue's attribute spelling ---------------------------------------------------------
#
# Renaming `property` to `attributes` was never enough. The two sources state an attribute's
# permitted values completely differently, and every consumer reads only the account spelling --
# so a hand-configured install fetched its published model, stored it, and then threw it away
# ("stored digital model is unusable; using the hardcoded profile"), silently falling back to a
# per-product hardcoded profile that an unrecognised appliance does not have. Found by onboarding a
# appliance with no account configured; invisible to every test because none fed a real catalogue
# document to `profile_from_device_config`.


def _catalogue_attr(name, data_type, variants, **extra):
    """One attribute exactly as the published catalogue spells it."""
    return {
        "name": name, "dataType": data_type, "description": "desc-" + name,
        "invisible": False, "readable": True, "writable": True, "writeType": "G",
        "standardType": "1", "variants": variants, **extra,
    }


def test_catalogue_enums_become_the_value_range_every_consumer_reads() -> None:
    """`enumList[{stdValue, description}]` is the account model's `valueRange.dataList`.

    `desc` is load-bearing rather than decoration: a code the Haier-wide STD table does not know is
    resolved by keyword against exactly that text before it is dropped, so losing it silently
    narrows what a model can express.
    """
    cfg = normalize_public_config({"property": [
        _catalogue_attr("operationMode", "enum", {"enumList": [
            {"stdValue": "1", "description": "制冷"},
            {"stdValue": "6", "description": "送风"},
        ]}),
    ]})
    attr = cfg["attributes"][0]
    assert attr["valueRange"] == {
        "type": "LIST",
        "dataList": [{"data": "1", "desc": "制冷"},
                     {"data": "6", "desc": "送风"}],
    }
    assert attr["desc"] == "desc-operationMode"        # description -> desc
    assert attr["operationType"] == "G"                # writeType -> operationType
    assert "variants" not in attr                      # one spelling of one fact, not two


def test_catalogue_bools_become_a_list_of_false_and_true() -> None:
    """`boolList` carries the strings "false"/"true", which is what the account model lists too --
    so the write path keeps working on the model's own codes rather than on 0/1."""
    cfg = normalize_public_config({"property": [
        _catalogue_attr("onOffStatus", "bool", {"boolList": [
            {"stdValue": "false", "description": "off"}, {"stdValue": "true", "description": "on"},
        ]}),
    ]})
    assert cfg["attributes"][0]["valueRange"] == {
        "type": "LIST",
        "dataList": [{"data": "false", "desc": "off"}, {"data": "true", "desc": "on"}],
    }


@pytest.mark.parametrize(
    ("kind", "data_type", "expected_type"),
    [("doubleStep", "double", "Double"), ("intStep", "int", "Int")],
)
def test_catalogue_steps_become_bounded_ranges(kind, data_type, expected_type) -> None:
    """Both step kinds become `valueRange.STEP`, stringified as the account model states them."""
    cfg = normalize_public_config({"property": [
        _catalogue_attr("targetTemperature", data_type,
                        {kind: {"minValue": 16, "maxValue": 30, "step": 1, "unit": "℃"}}),
    ]})
    assert cfg["attributes"][0]["valueRange"] == {
        "type": "STEP",
        "dataStep": {"dataType": expected_type, "minValue": "16", "maxValue": "30",
                     "step": "1", "unit": "℃"},
    }


def test_an_attribute_whose_range_cannot_be_read_gets_none_at_all() -> None:
    """The safe failure is no range, never a permissive one.

    An attribute with no range is refused by the write validator, so an unreadable range costs a
    control. Inventing bounds would instead let an out-of-range value reach the appliance, which is
    the one genuinely dangerous way for this to fail -- that half is asserted against the real
    validator in the integration suite, which is where the two packages meet.
    """
    cfg = normalize_public_config({"property": [
        # The real population: free-text attributes carry no `variants` key at all. Across every
        # published air-conditioner model they are the ONLY ones without a range -- 26 of
        # 49,855 attributes, every one of them a `string`, `stringYMD` or `stringHMS` (clientId,
        # token, softVersion, date, irCode...). A string has no enumerable range, so having none is
        # correct rather than missing.
        {"name": "token", "dataType": "string", "description": "t", "invisible": False,
         "readable": True, "writable": True, "standardType": "1"},
        {"name": "date", "dataType": "stringYMD", "description": "d", "invisible": False,
         "readable": True, "writable": True, "standardType": "1"},
        # ...and the defensive cases, which no published model produces but which cost nothing.
        _catalogue_attr("weird", "enum", {"somethingElse": [{"stdValue": "1"}]}),
        _catalogue_attr("nulled", "enum", None),
        _catalogue_attr("wrongtype", "enum", ["not", "a", "mapping"]),
    ]})
    assert [a["name"] for a in cfg["attributes"]] == [
        "token", "date", "weird", "nulled", "wrongtype",
    ]
    for attr in cfg["attributes"]:
        assert "valueRange" not in attr


def test_unknown_attribute_fields_survive_and_nameless_entries_do_not() -> None:
    """Carry what is not understood; drop only what cannot be referred to.

    A field this adapter has never seen is still the vendor describing the attribute, so dropping it
    would lose information for no reason -- but an entry with no name cannot be looked up by any
    consumer, and keeping it only invites a KeyError somewhere later.
    """
    cfg = normalize_public_config({"property": [
        _catalogue_attr("x", "bool", {"boolList": []}, somethingNew="keep me", code=7),
        {"dataType": "bool", "variants": {"boolList": []}},          # no name
        "not even a mapping",
    ]})
    assert len(cfg["attributes"]) == 1
    assert cfg["attributes"][0]["somethingNew"] == "keep me"
    assert cfg["attributes"][0]["code"] == 7


def test_a_model_already_in_the_account_spelling_is_left_exactly_alone() -> None:
    """Some published models arrive already spelled the modern way, and must not be re-adapted.

    Across every published air-conditioner model the section name and the inner spelling
    always agree -- 153 documents use `property` with `variants`, 18 use `attributes` with
    `valueRange`, and none mixes them. That is what makes keying this on the section name correct
    rather than merely convenient, so it is asserted here and not assumed.
    """
    already = {"name": "onOffStatus", "desc": "on/off", "operationType": "IG", "readable": True,
               "writable": True, "invisible": False, "code": 3,
               "valueRange": {"type": "LIST", "dataList": [{"data": "true", "desc": "on"}]}}
    cfg = normalize_public_config({"attributes": [dict(already)]})
    assert cfg["attributes"] == [already]


def test_a_value_set_narrowing_is_not_a_lock() -> None:
    """A rule that limits an attribute's VALUES must not be read as taking it away.

    ``logicLimit``'s action names the field it rewrites: ``W`` its writability, ``V`` its permitted
    values, ``WV`` both. Only ``W`` is a lock -- and a ``V`` action carries **no ``writable`` key at
    all**, so the old ``a.get("writable", False)`` turned every narrowing into a lock. 611 published
    products carry at least one, almost all of them on ``windDirectionVertical`` or ``windSpeed`` in
    an ordinary running mode, so the swing or fan-speed control went unavailable while the unit was
    merely cooling.

    The vendor's other serialisation states it outright: there a ``WV`` action is ``writable: true``
    **with** a ``valueRange``, which is the shape asserted below.
    """
    from haismart_extractor.cloud import _adapt_logic_limit

    adapted = _adapt_logic_limit([{
        "priority": 7,
        "trigger": {"relation": "AND", "invalidCode": "50002",
                    "condition": [{"name": "operationMode", "value": ["1"]}]},
        "action": [
            {"name": "windDirectionVertical", "dataType": "enum", "rewriteFields": "V",
             "variants": {"enumList": [{"stdValue": "0", "description": "fixed"},
                                       {"stdValue": "8", "description": "auto"}]}},
            {"name": "rapidMode", "dataType": "bool", "rewriteFields": "W", "writable": False},
        ],
    }])
    narrowed, locked = adapted[0]["actions"]
    # the narrowing says nothing about writability, and `lock_reasons` locks on `writable is False`
    assert "writable" not in narrowed
    assert narrowed["valueRange"]["dataList"] == [{"data": "0", "desc": "fixed"},
                                                  {"data": "8", "desc": "auto"}]
    # ...while a real lock in the same rule is untouched
    assert locked == {"name": "rapidMode", "writable": False}


def test_the_co_command_operator_comes_from_the_request_group() -> None:
    """The operator over a co-command's conditions is the INNER relation, not the trigger's.

    A ``logicPatch`` trigger holds up to two groups -- ``requestParam`` (what the write asks for) and
    ``reportValue`` (what the unit currently reports) -- each with its own ``relation``, and
    ``trigger.relation`` combines the two GROUPS. Calibrated against the account-scoped copy of one
    product's ten rules, which states the operator outright: it equals the inner relation on all ten
    and differs from the outer on nine.
    """
    from haismart_extractor.cloud import _adapt_logic_limit, _adapt_logic_patch

    def rule(outer: str, inner: str) -> dict:
        return {"actionType": "PREPEND",
                "action": [{"param": [{"name": "rapidMode", "value": "false"}]}],
                "trigger": {"relation": outer, "requestParam": {"relation": inner, "property": [
                    {"name": "silentSleepStatus",
                     "variants": {"boolList": [{"stdValue": "true"}]}},
                    {"name": "muteStatus",
                     "variants": {"boolList": [{"stdValue": "true"}]}}]}}}

    assert _adapt_logic_patch([rule("OR", "AND")])[0]["pendingCondition"]["operator"] == "AND"
    assert _adapt_logic_patch([rule("AND", "OR")])[0]["pendingCondition"]["operator"] == "OR"

    # `logicLimit`'s trigger has no such nesting -- its conditions and alarms sit directly under the
    # one relation -- so that section is read from the trigger, and stays that way.
    limit = _adapt_logic_limit([{
        "trigger": {"relation": "OR",
                    "condition": [{"name": "onOffStatus", "value": ["false"]},
                                  {"name": "selfCleaningStatus", "value": ["true"]}]},
        "action": [{"name": "targetTemperature", "rewriteFields": "W", "writable": False}],
    }])
    assert limit[0]["trigger"]["operator"] == "OR"


# --- region / data-centre routing (issue #18: India accounts live on the -sea centre) ---


def test_domains_for_zone_selects_the_data_centre() -> None:
    """zoneInfo 91 (India) -> the -sea centre; every other zone -> Singapore (-sgp).

    Reproduces the app's MultiDataCenter selector so the device list, token refresh, digital model
    and localKey gateway are all looked up in the centre that actually holds the account.
    """
    india = Domains.for_zone("91")
    assert india.uhome == "uhome-sea.haieriot.net"
    assert india.uws == "uws-sea.haieriot.net"
    assert india.gateway == "gw-sea.haieriot.net"
    assert Domains.for_zone("+91").uhome == "uhome-sea.haieriot.net"  # a typed "+" is tolerated
    for zone in ("66", "65", "0", "", None):  # only India shards to -sea; the rest are Singapore
        sgp = Domains.for_zone(zone)
        assert sgp.uhome == "uhome-sgp.haieriot.net"
        assert sgp.uws == "uws-sgp.haieriot.net"
        assert sgp.gateway == "gw-sgp.haieriot.net"
    # the account/login host is uhome-sea for BOTH centres -- which is why login already worked for
    # an India account even while its device list was being read from the wrong (empty) centre
    assert india.login == Domains.for_zone("66").login == "uhome-sea.haieriot.net"


async def test_india_account_reads_its_device_list_from_the_sea_centre() -> None:
    """The reporter's bug: zone 91 signed in but the device list on -sgp was empty. A client built
    with only the zone must query the India centre, where the devices are."""
    resp = json.dumps({"retCode": "00000", "data": {"deviceInfos": [
        {"baseInfo": {"deviceId": "A0822259729A", "deviceName": "Air Conditioner",
                      "deviceType": "0201201b", "wifiType": "2008610800", "isOnline": True}},
    ]}})
    cap = Capture(Response(200, resp))
    cloud = HaierCloud(AppCredentials("a", "k", "CID"), "TOKEN", zone_info="91", transport=cap)

    devices = await cloud.list_devices_v2()

    assert cap.request.url == "https://uhome-sea.haieriot.net/uplussea/devices/v2/user/devices"
    assert [d.device_id for d in devices] == ["A0822259729A"]


async def test_india_account_refresh_and_model_use_the_sea_centre() -> None:
    """Token refresh and the digital-model call follow the same centre as the device list."""
    cap = Capture(Response(200, json.dumps(
        {"retCode": "00000", "data": {"accountToken": "2_NEW", "refreshToken": "2_RT"}})))
    cloud = HaierCloud(AppCredentials("a", "k", "CID"), "OLD", zone_info="91", transport=cap)
    await cloud.refresh_token("2_RT")
    assert cap.request.url == "https://uhome-sea.haieriot.net/uplussea/accounts/v1/user/refreshToken"

    model = {"attributes": []}
    cap2 = Capture(Response(200, json.dumps({"retCode": "00000", "detailInfo": {"D1": json.dumps(model)}})))
    cloud2 = HaierCloud(AppCredentials("a", "k", "CID"), "T", zone_info="91", transport=cap2)
    await cloud2.get_digital_model("D1")
    assert cap2.request.url == "https://uws-sea.haieriot.net/shadow/v1/devdigitalmodels"


async def test_login_routes_the_client_to_the_account_region() -> None:
    """login with zone 91 returns a client already pointed at the India centre, so the device-list
    call that follows does not have to be told the region a second time."""
    resp = {"data": {"tokenInfo": {"uhomeAccessToken": "2_A", "refreshToken": "2_R"}}}
    client, _ = await HaierCloud.login(
        AppCredentials("a", "k", "c"), "u@e.com", "pw",
        zone_info="91", transport=Capture(Response(200, json.dumps(resp))),
    )
    assert client.domains.uhome == "uhome-sea.haieriot.net"
    assert client.domains.gateway == "gw-sea.haieriot.net"
    # a non-India login still lands on Singapore, unchanged
    client2, _ = await HaierCloud.login(
        AppCredentials("a", "k", "c"), "u@e.com", "pw",
        zone_info="66", transport=Capture(Response(200, json.dumps(resp))),
    )
    assert client2.domains.uhome == "uhome-sgp.haieriot.net"


async def test_an_explicitly_pinned_domains_is_not_overridden_by_the_zone() -> None:
    """A caller that passes domains= keeps them: the zone only picks the centre when nothing is
    pinned (the yanshou/acceptance hosts, for instance, are selected explicitly)."""
    pinned = Domains(login="uhome-sea-yanshou.haieriot.net")
    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", zone_info="91", domains=pinned)
    assert cloud.domains is pinned


# --- retained accounts (issue #22): the India centre holds them whatever their region ---


def test_domains_for_account_follows_the_identify_flag() -> None:
    """The app's selector has a second input beside the zone: the account's ``identify``, from the
    sign-in reply. ``"1"`` is an ordinary account (the zone decides); any other value marks a
    *retained* account, whose device list, digital model, token refresh and key gateway are all in
    the India centre, whatever the zone. Absent means "not told": the zone decides, as it did for
    every account before the flag was read."""
    for zone in ("60", "66", "65", "0"):
        assert Domains.for_account(zone, "0") == Domains.for_zone("91")      # retained -> India
        assert Domains.for_account(zone, "2") == Domains.for_zone("91")
        assert Domains.for_account(zone, "1") == Domains.for_zone(zone)      # ordinary -> zone
        assert Domains.for_account(zone, " 1 ") == Domains.for_zone(zone)
        for unknown in (None, "", "  "):
            assert Domains.for_account(zone, unknown) == Domains.for_zone(zone)
    # India is India whatever the flag says
    for flag in ("1", "0", None):
        assert Domains.for_account("91", flag) == Domains.for_zone("91")
    assert Domains.for_account("60", 0) == Domains.for_zone("91")   # a number from JSON still counts


async def test_a_retained_login_routes_every_device_call_to_the_india_centre() -> None:
    """Issue #22: a Malaysian account (zone 60) signed in, then read an EMPTY device list from
    Singapore and ``errNo=15`` from gw-sgp. Its sign-in reply says ``identify`` is not ``"1"`` --
    the app then sends uhome, uws and gw to the India hosts -- so the client must too."""
    calls: list[Request] = []

    async def transport(req: Request) -> Response:
        calls.append(req)
        if req.url.endswith(LOGIN_PATH):
            return Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {
                "uhomeAccessToken": "2_A", "refreshToken": "2_R",
                "zoneInfo": "60", "identify": "0"}}}))
        return Response(200, json.dumps({"retCode": "00000", "data": {"deviceInfos": []}}))

    client, result = await HaierCloud.login(
        AppCredentials("a", "k", "c"), "u@e.com", "pw", zone_info="60", transport=transport
    )
    assert result.identify == "0"
    assert client.identify == "0"
    assert client.domains == Domains.for_zone("91")
    assert client.domains.gateway == "gw-sea.haieriot.net"

    await client.list_devices_v2()
    assert calls[-1].url == "https://uhome-sea.haieriot.net" + DEVICE_LIST_PATH_V2
    # the app puts the account's identify on every request after sign-in
    assert calls[-1].headers["identify"] == "0"
    assert calls[-1].headers["zoneInfo"] == "60"      # the region itself is unchanged
    assert "identify" not in calls[0].headers         # the password sign-in itself sends none


async def test_an_ordinary_login_stays_on_its_zone_centre() -> None:
    """``identify: "1"`` is what an ordinary account gets (measured on a zone-66 account whose
    appliances are on Singapore): nothing moves."""
    resp = {"retCode": "00000", "data": {"tokenInfo": {
        "uhomeAccessToken": "2_A", "refreshToken": "2_R", "zoneInfo": "66", "identify": "1"}}}
    client, result = await HaierCloud.login(
        AppCredentials("a", "k", "c"), "u@e.com", "pw",
        zone_info="66", transport=Capture(Response(200, json.dumps(resp))),
    )
    assert result.identify == "1"
    assert client.domains == Domains.for_zone("66")
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {"deviceInfos": []}})))
    client._transport = cap
    await client.list_devices_v2()
    assert cap.request.url == "https://uhome-sgp.haieriot.net" + DEVICE_LIST_PATH_V2
    assert cap.request.headers["identify"] == "1"


async def test_a_login_that_carries_no_identify_changes_nothing() -> None:
    """No flag, no header and no move: the zone decides, exactly as before the flag was read."""
    resp = {"retCode": "00000", "data": {"tokenInfo": {"uhomeAccessToken": "2_A", "refreshToken": "2_R"}}}
    client, result = await HaierCloud.login(
        AppCredentials("a", "k", "c"), "u@e.com", "pw",
        zone_info="60", transport=Capture(Response(200, json.dumps(resp))),
    )
    assert result.identify == ""
    assert client.identify == ""
    assert client.domains == Domains.for_zone("60")
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {"deviceInfos": []}})))
    client._transport = cap
    await client.list_devices_v2()
    assert "identify" not in cap.request.headers


async def test_a_stored_retained_flag_routes_the_refresh_itself() -> None:
    """A client rebuilt from a stored account (every key refresh) starts in the right centre, so
    even the token refresh -- the first call it makes -- goes where the app sends it."""
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {
        "accountToken": "2_NEW", "refreshToken": "2_RT", "identify": "0"}}})))
    cloud = HaierCloud(AppCredentials("a", "k", "CID"), "OLD", zone_info="60", identify="0",
                       transport=cap)
    result = await cloud.refresh_token("2_RT")
    assert cap.request.url == "https://uhome-sea.haieriot.net" + ACCOUNT_REFRESH_PATH
    assert cap.request.headers["identify"] == "0"
    assert result.identify == "0"


async def test_a_refresh_that_reports_the_flag_moves_the_client() -> None:
    """The refresh reply carries ``identify`` too (the app re-reads it there and restarts its SDK
    when it changes). A client that did not know it follows the reply for every later call."""
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {
        "accountToken": "2_NEW", "refreshToken": "2_RT", "identify": "0"}}})))
    cloud = HaierCloud(AppCredentials("a", "k", "CID"), "OLD", zone_info="60", transport=cap)
    assert cloud.domains == Domains.for_zone("60")
    await cloud.refresh_token("2_RT")
    assert cloud.identify == "0"
    assert cloud.domains == Domains.for_zone("91")
    # and back: an account the reply calls ordinary returns to its zone's centre
    cap.response = Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {
        "accountToken": "2_NEW", "refreshToken": "2_RT", "identify": "1"}}}))
    await cloud.refresh_token("2_RT")
    assert cloud.domains == Domains.for_zone("60")
    # a reply that says nothing leaves what the client knew
    cap.response = Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {
        "accountToken": "2_NEW", "refreshToken": "2_RT"}}}))
    await cloud.refresh_token("2_RT")
    assert cloud.identify == "1"
    assert cloud.domains == Domains.for_zone("60")


async def test_pinned_domains_are_not_moved_by_the_identify_flag() -> None:
    pinned = Domains(login="uhome-sea-yanshou.haieriot.net")
    cap = Capture(Response(200, json.dumps({"retCode": "00000", "data": {"tokenInfo": {
        "accountToken": "2_NEW", "refreshToken": "2_RT", "identify": "0"}}})))
    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", zone_info="60", identify="0",
                       domains=pinned, transport=cap)
    assert cloud.domains is pinned
    await cloud.refresh_token("2_RT")
    assert cloud.domains is pinned
async def test_a_catalogue_that_ignores_paging_does_not_loop_forever() -> None:
    """A server that answers every index with the same full page must end the sweep, not spin."""
    same = json.dumps({"retCode": "00000", "data": {"prodInfos": [
        {"prodNo": f"AAA{n:05d}", "model": f"M{n}"} for n in range(20)]}})
    calls = 0

    async def transport(request: Request) -> Response:
        nonlocal calls
        calls += 1
        assert calls < 200, "catalogue sweep did not terminate"
        return Response(200, same)

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=transport)
    rows = await cloud.list_ac_products()
    assert len(rows) == 20


async def test_a_page_already_listed_under_another_app_type_does_not_end_the_listing() -> None:
    """`seen` spans the app types, so a page of already-collected products is ordinary: the next
    app type's later pages must still be fetched."""
    shared = [{"prodNo": f"AAA{n:05d}", "model": f"M{n}"} for n in range(20)]
    later = [{"prodNo": "NEW00001", "model": "ONLY-IN-LATER-PAGE"}]

    def page(rows: list[dict]) -> str:
        return json.dumps({"retCode": "00000", "data": {"prodInfos": rows}})

    async def transport(request: Request) -> Response:
        body = json.loads(request.body)
        if body["index"] == 0:
            return Response(200, page(shared))
        if body["index"] == 20 and body["appTypeCode"] == AC_APP_TYPE_CODES[1]:
            return Response(200, page(later))
        return Response(200, page([]))

    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=transport)
    rows = await cloud.list_ac_products()
    assert "NEW00001" in {r.product_code for r in rows}


async def test_a_refresh_without_an_access_token_does_not_echo_the_refresh_token() -> None:
    cap = Capture(Response(200, json.dumps(
        {"retCode": "00000", "retInfo": "ok", "data": {"refreshToken": "2_SECRET_RT"}})))
    cloud = HaierCloud(AppCredentials("a", "k", "c"), "T", transport=cap)
    with pytest.raises(CloudError) as err:
        await cloud.refresh_token("2_SECRET_RT")
    assert "2_SECRET_RT" not in str(err.value)
    assert "refreshToken" in str(err.value)     # the keys it did send are still named


async def test_a_login_without_tokens_does_not_echo_the_response_values() -> None:
    cap = Capture(Response(200, json.dumps(
        {"retCode": "00000", "data": {"tokenInfo": {"uhomeUserId": "SECRET_USER_1"}}})))
    with pytest.raises(CloudError) as err:
        await HaierCloud.login(
            AppCredentials("a", "k", "c"), "me@x.com", "pw", transport=cap
        )
    assert "SECRET_USER_1" not in str(err.value)
