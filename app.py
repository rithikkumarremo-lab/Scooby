async def budget(request: Request):
    body = await _json(request)
    approve = body.get("approve_paid")
    limit = body.get("daily_usd_limit")

    if not isinstance(approve, bool):
        return JSONResponse(
            {"error": "approve_paid must be true or false"},
            status_code=400
        )

    if isinstance(limit, bool) or not isinstance(limit, (int, float)):
        return JSONResponse(
            {"error": "daily_usd_limit must be a number"},
            status_code=400
        )

    if approve:
        owner_key = os.environ.get("SCOOBY_OWNER_KEY", "")
        supplied_key = request.headers.get("X-Scooby-Owner-Key", "")

        if len(owner_key) < 32 or not hmac.compare_digest(
            supplied_key.encode(),
            owner_key.encode()
        ):
            return JSONResponse(
                {"error": "Owner authorization required"},
                status_code=403
            )

    try:
        guard.set_budget(approve, float(limit))
    except ValueError as e:
        return JSONResponse(
            {"error": str(e)},
            status_code=400
        )

    return await providers_status(request)
