"""Reference data for the UI: what Windows' error codes mean (windows_error_codes)."""
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

import windows_error_codes
from auth import require_any_permission

router = APIRouter(tags=["Reference"])

# The table never changes while the server runs: built once, answered with an ETag so a browser asks
# again at most daily and gets 304 without a body
_BODY = json.dumps(windows_error_codes.table(), separators=(",", ":"), sort_keys=True)
_ETAG = '"' + hashlib.sha256(_BODY.encode()).hexdigest()[:16] + '"'


@router.get("/api/v1/reference/error-codes",
            dependencies=[Depends(require_any_permission("packages:read", "jobs:read", "deployments:read"))])
async def error_codes(request: Request):
    """What Windows' codes mean: `codes` by HRESULT ("0x8024000B": {symbol, meaning}), `exitCodes` by
    installer exit code ("1603": {symbol, meaning}), `source`. For whoever sees update results, jobs or
    deployments; cached for a day."""
    headers = {"ETag": _ETAG, "Cache-Control": "private, max-age=86400"}
    if request.headers.get("if-none-match") == _ETAG:
        return Response(status_code=304, headers=headers)
    return Response(content=_BODY, media_type="application/json", headers=headers)


@router.get("/api/v1/reference/error-codes/lookup",
            dependencies=[Depends(require_any_permission("packages:read", "jobs:read", "deployments:read"))])
async def lookup_error_codes(response: Response, codes: str = Query(max_length=2000)):
    """Single codes that are not in the table above, comma-separated ("0x800713A5,0x80310000"; at most 100):
    `codes` by the HRESULT as it is shown ({symbol, meaning}; the meaning is "" when only the symbol is known).
    Unknown codes are left out."""
    values = [value for value in (part.strip() for part in codes.split(",")) if value]
    if len(values) > 100:
        raise HTTPException(status_code=400, detail="at most 100 codes")
    found = (windows_error_codes.describe(value) for value in values)
    response.headers["Cache-Control"] = "private, max-age=86400"
    return {"codes": {f["code"]: {"symbol": f["symbol"], "meaning": f["meaning"]} for f in found if f}}
