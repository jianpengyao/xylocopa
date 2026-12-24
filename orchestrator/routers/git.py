"""Git routes — log, status, branches, worktrees, merge, checkout.

Not async: git can take a minute, and FastAPI runs such routes in threads.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from database import get_db
from git_manager import GitManager
from route_helpers import get_project_or_404

router = APIRouter(prefix="/api/git", tags=["git"])


def project_path(project: str, db: Session = Depends(get_db)) -> str:
    return get_project_or_404(db, project).path


def git_manager(request: Request) -> GitManager:
    gm = getattr(request.app.state, "git_manager", None)
    if not gm:
        raise HTTPException(status_code=503, detail="Git manager not available")
    return gm


@router.get("/{project}/log")
def git_log(limit: int = 30, path: str = Depends(project_path), gm: GitManager = Depends(git_manager)):
    """Get recent git commits for a project."""
    return gm.get_log(path, limit=limit)


@router.get("/{project}/status")
def git_status(path: str = Depends(project_path), gm: GitManager = Depends(git_manager)):
    """Get git status (staged, unstaged, untracked) for a project."""
    status = gm.get_status(path)
    if "error" in status:
        raise HTTPException(status_code=409, detail=status["error"])
    return status


@router.get("/{project}/branches")
def git_branches(path: str = Depends(project_path), gm: GitManager = Depends(git_manager)):
    """Get branches for a project."""
    return gm.get_branches(path)


@router.get("/{project}/worktrees")
def git_worktrees(path: str = Depends(project_path), gm: GitManager = Depends(git_manager)):
    """List git worktrees for a project."""
    return gm.get_worktrees(path)


@router.post("/{project}/push")
def git_push(path: str = Depends(project_path), gm: GitManager = Depends(git_manager)):
    """Push current branch to origin."""
    result = gm.push(path, gm.get_current_branch(path))
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result.get("error", "Push failed"))
    return result


@router.post("/{project}/merge/{branch:path}")
def git_merge(branch: str, path: str = Depends(project_path), gm: GitManager = Depends(git_manager)):
    """Merge a branch into the current branch for a project."""
    result = gm.merge_branch(path, branch)
    if not result.get("success"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.post("/{project}/checkout/{branch:path}")
def git_checkout(branch: str, path: str = Depends(project_path), gm: GitManager = Depends(git_manager)):
    """Checkout a branch for a project."""
    result = gm.checkout(path, branch)
    if result.startswith("ERROR:"):
        raise HTTPException(status_code=409, detail=result.removeprefix("ERROR: "))
    return {"success": True, "branch": branch, "message": result}
