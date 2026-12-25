"""Event routes for the API server."""

import asyncio
import json
import logging
import math
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
from uuid import uuid4

from eventuali import Aggregate, Event, EventStore
from fastapi import APIRouter, Depends, HTTPException, Query
from sse_starlette.sse import EventSourceResponse

from ..dependencies.database import get_event_store, db_manager
from ..models.events import (
    EventRequest,
    EventResponse,
    EventsResponse,
    EventItem,
    GetEventsRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["events"])

MAX_ATTEMPTS = 10
MAX_DEPTH = 64


def find_input_error(request: EventRequest, text_field: Optional[str]) -> Optional[str]:
    """Describe the first value of the request that is outside the limits."""
    if request.timestamp and request.timestamp.tzinfo:
        try:
            request.timestamp.astimezone(timezone.utc)
        except OverflowError:
            return "timestamp must be in the years 1 to 9999 in UTC"

    if not isinstance(request.attributes.get(text_field), (str, type(None))):
        return f"{text_field} must be text"

    values = [
        (value, 0) for value in (
            request.name, request.aggregate_id, request.causation_id,
            request.correlation_id, request.attributes
        )
    ]
    while values:
        value, depth = values.pop()
        if depth > MAX_DEPTH and isinstance(value, (dict, list)):
            return f"attributes can have at most {MAX_DEPTH} nested levels"
        if isinstance(value, dict):
            if any(name.startswith("$") for name in value):
                return "attribute names cannot start with $"
            values += [(item, depth + 1) for pair in value.items() for item in pair]
        elif isinstance(value, list):
            values += [(item, depth + 1) for item in value]
        elif isinstance(value, int) and not -2**63 <= value < 2**64:
            return "attributes can hold only integers from -2^63 to 2^64-1"
        elif isinstance(value, float) and not math.isfinite(value):
            return "attributes can hold only finite numbers"
        elif isinstance(value, str) and any("\ud800" <= c <= "\udfff" for c in value):
            return "text must be valid Unicode"
    return None


def check_input(request: EventRequest, text_field: Optional[str] = None) -> None:
    """Refuse a request with a value outside the limits."""
    error = find_input_error(request, text_field)
    if error:
        raise HTTPException(status_code=422, detail=error)


class ServerEvent(Event):
    """Base class for the events of this server."""
    
    def model_dump(self, **kwargs) -> Dict[str, Any]:
        """Convert to JSON types: the store replaces an ID or time that is not text."""
        return super().model_dump(**{"mode": "json", **kwargs})


class EventLog(Aggregate):
    """An aggregate that stores events and has no other state."""
    
    aggregate_type: str
    
    def get_aggregate_type(self) -> str:
        """Get the aggregate type of the events."""
        return self.aggregate_type
    
    def apply_agent_event(self, event: Event) -> None:
        """Accept an agent event."""
    
    def apply_workflow_event(self, event: Event) -> None:
        """Accept a workflow event."""
    
    def apply_system_event(self, event: Event) -> None:
        """Accept a system event."""


async def append_event(store: EventStore, event: ServerEvent) -> None:
    """Store an event as the next version of its aggregate."""
    if event.timestamp.tzinfo is None:
        event.timestamp = event.timestamp.replace(tzinfo=timezone.utc)
    
    lock = db_manager.write_lock
    try:
        await asyncio.wait_for(lock.acquire(), db_manager.config.database_timeout)
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=503, detail="The event store is busy, try again"
        )
    try:
        version = await store.get_aggregate_version(event.aggregate_id) or 0
        for _ in range(MAX_ATTEMPTS):
            log = EventLog(
                id=event.aggregate_id,
                version=version,
                aggregate_type=event.aggregate_type
            )
            log.apply(event)
            try:
                return await store.save(log)
            except Exception:
                try:
                    newer = await store.load_events(event.aggregate_id, version)
                except Exception as e:
                    logger.error(f"Error loading events after a failed save: {e}")
                    newer = []
                # The store can fail after it stored the event
                if str(event.event_id) in [str(e.event_id) for e in newer]:
                    return
                # Try again only if another process took this version
                if not newer:
                    raise
                version = newer[-1].aggregate_version
    finally:
        lock.release()

    raise HTTPException(
        status_code=503,
        detail="Too many writers for this aggregate, try again"
    )


class AgentEvent(ServerEvent):
    """Agent lifecycle events."""
    
    def __init__(
        self,
        event_name: str,
        agent_name: str,
        agent_id: str,
        workflow_id: Optional[str] = None,
        parent_agent_id: Optional[str] = None,
        attributes: Optional[Dict[str, Any]] = None,
        **kwargs
    ):
        super().__init__(
            aggregate_id=agent_id,
            aggregate_type="agent_aggregate",
            event_type="AgentEvent",
            **kwargs
        )
        self.event_name = event_name
        self.agent_name = agent_name
        self.agent_id = agent_id
        self.workflow_id = workflow_id
        self.parent_agent_id = parent_agent_id
        self.attributes = attributes or {}


class WorkflowEvent(ServerEvent):
    """Workflow lifecycle events."""
    
    def __init__(
        self,
        event_name: str,
        workflow_id: str,
        user_prompt: Optional[str] = None,
        attributes: Optional[Dict[str, Any]] = None,
        **kwargs
    ):
        super().__init__(
            aggregate_id=workflow_id,
            aggregate_type="workflow_aggregate",
            event_type="WorkflowEvent",
            **kwargs
        )
        self.event_name = event_name
        self.workflow_id = workflow_id
        self.user_prompt = user_prompt
        self.attributes = attributes or {}


class SystemEvent(ServerEvent):
    """System lifecycle events."""
    
    def __init__(
        self,
        event_name: str,
        session_id: Optional[str] = None,
        attributes: Optional[Dict[str, Any]] = None,
        **kwargs
    ):
        aggregate_id = session_id or "system"
        super().__init__(
            aggregate_id=aggregate_id,
            aggregate_type="system_aggregate",
            event_type="SystemEvent",
            **kwargs
        )
        self.event_name = event_name
        self.session_id = session_id
        self.attributes = attributes or {}


@router.post("/emit/agent", response_model=EventResponse)
async def emit_agent_event(
    request: EventRequest,
    store=Depends(get_event_store)
) -> EventResponse:
    """Emit an agent event."""
    check_input(request, "agent_name")
    try:
        event = AgentEvent(
            event_name=request.name,
            agent_name=request.attributes.get("agent_name", ""),
            agent_id=request.aggregate_id or str(uuid4()),
            workflow_id=request.correlation_id,
            parent_agent_id=request.causation_id,
            attributes=request.attributes,
            timestamp=request.timestamp or datetime.utcnow()
        )
        
        await append_event(store, event)
        
        return EventResponse(
            success=True,
            event_id=str(event.event_id),
            message=f"Agent event '{request.name}' emitted successfully",
            timestamp=event.timestamp
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error emitting agent event: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/emit/workflow", response_model=EventResponse)
async def emit_workflow_event(
    request: EventRequest,
    store=Depends(get_event_store)
) -> EventResponse:
    """Emit a workflow event."""
    check_input(request, "user_prompt")
    try:
        event = WorkflowEvent(
            event_name=request.name,
            workflow_id=request.aggregate_id or str(uuid4()),
            user_prompt=request.attributes.get("user_prompt"),
            attributes=request.attributes,
            timestamp=request.timestamp or datetime.utcnow()
        )
        
        await append_event(store, event)
        
        return EventResponse(
            success=True,
            event_id=str(event.event_id),
            message=f"Workflow event '{request.name}' emitted successfully",
            timestamp=event.timestamp
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error emitting workflow event: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/emit/system", response_model=EventResponse)
async def emit_system_event(
    request: EventRequest,
    store=Depends(get_event_store)
) -> EventResponse:
    """Emit a system event."""
    check_input(request)
    try:
        event = SystemEvent(
            event_name=request.name,
            session_id=request.aggregate_id,
            attributes=request.attributes,
            timestamp=request.timestamp or datetime.utcnow()
        )
        
        await append_event(store, event)
        
        return EventResponse(
            success=True,
            event_id=str(event.event_id),
            message=f"System event '{request.name}' emitted successfully",
            timestamp=event.timestamp
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error emitting system event: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/", response_model=EventsResponse)
async def get_events(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    event_type: Optional[str] = Query(None),
    aggregate_type: Optional[str] = Query(None),
    since: Optional[str] = Query(None)
) -> EventsResponse:
    """Get recent events."""
    try:
        events_data = await db_manager.get_recent_events(
            limit=limit,
            offset=offset,
            aggregate_type=aggregate_type,
            event_type=event_type,
            since=since
        )
        
        events = [EventItem(**event_data) for event_data in events_data]
        
        return EventsResponse(
            events=events,
            total=None,
            limit=limit,
            offset=offset
        )
        
    except Exception as e:
        logger.error(f"Error retrieving events: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/agents/{agent_id}")
async def get_agent_events(
    agent_id: str,
    limit: int = Query(100, ge=1, le=1000)
):
    """Get events for a specific agent."""
    try:
        events = await db_manager.get_agent_events(agent_id, limit)
        return {"events": events}
    except Exception as e:
        logger.error(f"Error retrieving agent events: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/workflows/{workflow_id}")
async def get_workflow_events(
    workflow_id: str,
    limit: int = Query(100, ge=1, le=1000)
):
    """Get events for a specific workflow."""
    try:
        events = await db_manager.get_workflow_events(workflow_id, limit)
        return {"events": events}
    except Exception as e:
        logger.error(f"Error retrieving workflow events: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/workflows/{workflow_id}/agents")
async def get_workflow_agents(workflow_id: str):
    """Get all agents that participated in a workflow."""
    try:
        agents = await db_manager.get_workflow_agents(workflow_id)
        return {"agents": agents}
    except Exception as e:
        logger.error(f"Error retrieving workflow agents: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stream")
async def stream_events(
    event_type: Optional[str] = Query(None),
    aggregate_type: Optional[str] = Query(None)
):
    """Stream events using Server-Sent Events."""
    
    async def event_generator():
        last_check = datetime.utcnow().isoformat()
        
        while True:
            try:
                events = await db_manager.get_recent_events(
                    limit=50,
                    since=last_check,
                    event_type=event_type,
                    aggregate_type=aggregate_type
                )
                
                for event in events:
                    yield {
                        "event": "event",
                        "data": json.dumps(event)
                    }
                
                last_check = datetime.utcnow().isoformat()
                await asyncio.sleep(1)
                
            except Exception as e:
                logger.error(f"Error in event stream: {e}")
                yield {
                    "event": "error",
                    "data": json.dumps({"error": str(e)})
                }
                await asyncio.sleep(5)
    
    return EventSourceResponse(event_generator())