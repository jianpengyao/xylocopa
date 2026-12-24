"""New versions of the app: Monitor & Settings > Updates."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import updater
import updates

router = APIRouter(prefix="/api/updates", tags=["updates"])


class Switch(BaseModel):
    enabled: bool


class Wanted(BaseModel):
    version: str


# Plain `def`: they wait for GitHub or for a process, and FastAPI runs them in a thread.

@router.get("")
def get_updates():
    return updates.status()


@router.post("/look")
def look_for_updates():
    updates.look()
    return updates.status()


@router.post("/auto")
def set_updates_auto(body: Switch):
    """Install new versions without a tap?"""
    updates.set_by_itself(body.enabled)
    return updates.status()


@router.post("/install")
def install_update(body: Wanted):
    status = updates.status()
    if body.version not in [r["version"] for r in status["releases"]]:
        raise HTTPException(status_code=404, detail=f"There is no version {body.version} to update to.")
    if updater.at_work():
        raise HTTPException(status_code=409, detail="An update is at work already.")
    updater.start("run", "you", body.version)
    return updates.status()
