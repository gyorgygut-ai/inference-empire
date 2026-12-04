from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
import httpx
import os

async def get_ephemeral_session_token(trusted_token: str) -> dict:
    """Get ephemeral session token from voice worker"""
    async with httpx.AsyncClient() as client:
        url = os.getenv("WORKER_URL", "http://localhost:8000") + "/v1/realtime/client_secrets"
        headers = {
            "Authorization": f"Bearer {trusted_token}",
            "Content-Type": "application/json",
        }
        response = await client.post(url, json={}, headers=headers)
        response.raise_for_status()
        return response.json()

async def establish_call(ephemeral_token: str, sdp_offer: str) -> dict | None:
    """Establish WebRTC call with ephemeral token and SDP offer"""
    async with httpx.AsyncClient() as client:
        url = os.getenv("WORKER_URL", "http://localhost:8000") + "/v1/realtime/calls"
        headers = {
            "Authorization": f"Bearer {ephemeral_token}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {"sdp": sdp_offer}
        response = await client.post(url, data=data, headers=headers)
        if response.status_code == 401:
            raise HTTPException(status_code=401, detail="Invalid or expired session token")
        if response.status_code == 422:
            raise HTTPException(status_code=422, detail="sdp is required")
        response.raise_for_status()
        return response.json()