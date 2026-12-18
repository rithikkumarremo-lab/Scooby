async def budget(request: Request):
    body = await _json(request)
    approve = body.get("approve_paid")
    limit = body.get("daily_usd_limit")

    if not isinstance(approve, bool):
        return JSONResponse(
            {"error": "approve_paid must be true or false"},
            status_code=400
        )

    if approve:
        return JSONResponse(
            {
                "error": "Paid AI approval requires separate owner authorization."
            },
            status_code=403
        )

    if isinstance(limit, bool) or not isinstance(limit, (int, float)):
        return JSONResponse(
            {"error": "daily_usd_limit must be a number"},
            status_code=400
        )

    try:
        guard.set_budget(False, float(limit))
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    return await providers_status(request)
