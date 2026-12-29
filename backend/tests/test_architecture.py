import pytest
from app.services.log_parser import LogParser
from app.services.architecture_detector import ArchitectureDetector

def test_detect_topology_and_roles():
    raw_logs = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/orders", "status": 200, "duration_ms": 35, "caller": "10.0.0.1", "downstream": "order-service"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90, "caller": "api-gateway", "downstream": "payment-service", "datastore": "postgres"}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "caller": "order-service", "datastore": "redis"}
    {"ts": "2026-10-12T10:00:03Z", "service": "notification-worker", "msg": "processed email event from kafka"}
    """
    events = LogParser.parse_text(raw_logs)
    arch = ArchitectureDetector.detect(events)

    service_names = {s.name for s in arch.services}
    assert "api-gateway" in service_names
    assert "order-service" in service_names
    assert "payment-service" in service_names
    assert "notification-worker" in service_names

    gw = next(s for s in arch.services if s.name == "api-gateway")
    assert gw.role == "gateway"
    assert gw.user_facing is True

    worker = next(s for s in arch.services if s.name == "notification-worker")
    assert worker.role == "worker"

    # Verify topology edges
    edges = {(e.source, e.target) for e in arch.topology}
    assert ("api-gateway", "order-service") in edges
    assert ("order-service", "payment-service") in edges

    # Verify datastores
    ds_names = {d.name for d in arch.datastores}
    assert "postgresql" in ds_names or "postgres" in ds_names
    assert "redis" in ds_names

def test_detect_failure_patterns_with_evidence():
    raw_logs = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "level": "ERROR", "status": 504, "msg": "gateway timeout waiting for response"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "level": "ERROR", "msg": "connection pool near limit: db pool exhausted"}
    """
    events = LogParser.parse_text(raw_logs)
    arch = ArchitectureDetector.detect(events)

    assert len(arch.failure_patterns) >= 2
    types = {f.pattern_type for f in arch.failure_patterns}
    assert "timeout_spike" in types or "upstream_unavailable" in types
    assert "resource_exhaustion" in types
    # Evidence lines must be non-empty
    for fp in arch.failure_patterns:
        assert len(fp.evidence_lines) > 0
def test_gateway_inferred_edges_when_partial_explicit():
    """Test that gateway gets inferred edges to services it doesn't explicitly call."""
    raw_logs = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/orders", "status": 200, "duration_ms": 35, "caller": "10.0.0.1", "downstream": "order-service"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90, "caller": "api-gateway", "datastore": "postgres"}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "datastore": "redis"}
    {"ts": "2026-10-12T10:00:03Z", "service": "inventory-service", "method": "GET", "path": "/items", "status": 200, "duration_ms": 45}
    """
    events = LogParser.parse_text(raw_logs)
    arch = ArchitectureDetector.detect(events)

    service_names = {s.name for s in arch.services}
    assert "api-gateway" in service_names
    assert "order-service" in service_names
    assert "payment-service" in service_names
    assert "inventory-service" in service_names

    # Gateway has explicit edge to order-service (via downstream field)
    edges = {(e.source, e.target) for e in arch.topology}
    assert ("api-gateway", "order-service") in edges

    # But gateway should also get inferred edges to payment-service and inventory-service
    # since they are business services and gateway has no explicit edges to them
    assert ("api-gateway", "payment-service") in edges
    assert ("api-gateway", "inventory-service") in edges


def test_gateway_inferred_edges_when_mostly_explicit():
    """Test that gateway gets inferred edges to remaining services when it has partial explicit edges.
    
    Scenario: gateway has explicit edges to 2 out of 3 business services,
    so 1 inferred edge is added for the missing service.
    """
    raw_logs = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/orders", "status": 200, "duration_ms": 35, "caller": "10.0.0.1", "downstream": "order-service"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90, "caller": "api-gateway", "datastore": "postgres"}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "datastore": "redis"}
    {"ts": "2026-10-12T10:00:03Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/payment", "status": 200, "duration_ms": 25, "caller": "10.0.0.1", "downstream": "payment-service"}
    {"ts": "2026-10-12T10:00:04Z", "service": "inventory-service", "method": "GET", "path": "/items", "status": 200, "duration_ms": 45}
    """
    events = LogParser.parse_text(raw_logs)
    arch = ArchitectureDetector.detect(events)

    service_names = {s.name for s in arch.services}
    assert "api-gateway" in service_names
    assert "order-service" in service_names
    assert "payment-service" in service_names
    assert "inventory-service" in service_names

    # Gateway has explicit edge to order-service (via downstream field) and payment-service (via downstream field)
    edges = {(e.source, e.target) for e in arch.topology}
    assert ("api-gateway", "order-service") in edges

    # Gateway has explicit edge to payment-service (via downstream field)
    assert ("api-gateway", "payment-service") in edges

    # But gateway should also get inferred edge to inventory-service
    # since it's a business service and gateway has no explicit edge to it
    assert ("api-gateway", "inventory-service") in edges


def test_gateway_inferred_edges_with_single_event():
    """Test that gateway gets inferred edges to business services when they have single events.
    
    Verifies the max(1, len // 2) count calculation works correctly when
    a business service has only 1 associated event.
    """
    raw_logs = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/orders", "status": 200, "duration_ms": 35, "caller": "10.0.0.1", "downstream": "order-service"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90, "caller": "api-gateway"}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "datastore": "redis"}
    {"ts": "2026-10-12T10:00:03Z", "service": "inventory-service", "method": "GET", "path": "/items", "status": 200, "duration_ms": 45}
    """
    events = LogParser.parse_text(raw_logs)
    arch = ArchitectureDetector.detect(events)

    service_names = {s.name for s in arch.services}
    assert "api-gateway" in service_names
    assert "order-service" in service_names
    assert "payment-service" in service_names
    assert "inventory-service" in service_names

    # Gateway has explicit edge to order-service (via downstream field)
    edges = {(e.source, e.target) for e in arch.topology}
    assert ("api-gateway", "order-service") in edges

    # Gateway should get inferred edges to payment-service and inventory-service
    # since they are business services and gateway has no explicit edges to them
    # (each has 1 event, so count = max(1, 1//2) = 1)
    assert ("api-gateway", "payment-service") in edges
    assert ("api-gateway", "inventory-service") in edges

    # Verify edge counts: order-service has 2 events (1 from gateway downstream + 1 from caller),
    # so order-service edge count should be 2. payment-service and inventory-service have 1 event each,
    # so inferred edge counts should be max(1, 1//2) = 1
    edge_count_map = {(e.source, e.target): e.call_count for e in arch.topology}
    assert edge_count_map.get(("api-gateway", "order-service")) == 2
    assert edge_count_map.get(("api-gateway", "payment-service")) == 1
    assert edge_count_map.get(("api-gateway", "inventory-service")) == 1


def test_gateway_no_inferred_edges_when_all_explicit():
    """Test that gateway gets NO inferred edges when it has explicit edges to ALL business services.
    
    Scenario: gateway has explicit edges to every business service,
    so the fallback heuristic should not add any inferred edges.
    """
    raw_logs = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/orders", "status": 200, "duration_ms": 35, "caller": "10.0.0.1", "downstream": "order-service"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90, "caller": "api-gateway", "datastore": "postgres"}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "datastore": "redis"}
    {"ts": "2026-10-12T10:00:03Z", "service": "inventory-service", "method": "GET", "path": "/items", "status": 200, "duration_ms": 45, "caller": "api-gateway", "downstream": "inventory-service"}
    {"ts": "2026-10-12T10:00:04Z", "service": "shipping-service", "method": "GET", "path": "/shipments", "status": 200, "duration_ms": 50, "caller": "api-gateway", "downstream": "shipping-service"}
    """
    events = LogParser.parse_text(raw_logs)
    arch = ArchitectureDetector.detect(events)

    service_names = {s.name for s in arch.services}
    assert "api-gateway" in service_names
    assert "order-service" in service_names
    assert "payment-service" in service_names
    assert "inventory-service" in service_names
    assert "shipping-service" in service_names

    # Gateway has explicit edges to ALL business services
    edges = {(e.source, e.target) for e in arch.topology}
    assert ("api-gateway", "order-service") in edges
    assert ("api-gateway", "payment-service") in edges
    assert ("api-gateway", "inventory-service") in edges
    assert ("api-gateway", "shipping-service") in edges

    # No inferred edges should be added since gateway has explicit edges to all services
    # The set of all possible gateway->service edges
    all_possible = {("api-gateway", s) for s in ["order-service", "payment-service", "inventory-service", "shipping-service"]}
    inferred_edges = all_possible - edges
    assert len(inferred_edges) == 0, f"Expected no inferred edges when all explicit edges exist, but got: {inferred_edges}"


def test_gateway_inferred_edges_complementary_behavior():
    """Test that gateway inferred edges work complementarily with explicit edge detection.
    
    Verifies the three scenarios:
    1. When gateway has partial explicit edges, inferred edges fill gaps (not complete fallback)
    2. When gateway has all explicit edges, no inferred edges are added (backward compatibility)
    3. When gateway has no explicit edges, inferred edges are added as fallback
    """
    from app.services.log_parser import LogParser
    from app.services.architecture_detector import ArchitectureDetector
    
    # Scenario 1: Gateway with partial explicit edges (1 of 3 business services)
    # Gateway has explicit edge to order-service only
    raw_logs_partial = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/orders", "status": 200, "duration_ms": 35, "caller": "10.0.0.1", "downstream": "order-service"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90, "caller": "api-gateway", "datastore": "postgres"}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "datastore": "redis"}
    {"ts": "2026-10-12T10:00:03Z", "service": "inventory-service", "method": "GET", "path": "/items", "status": 200, "duration_ms": 45}
    {"ts": "2026-10-12T10:00:04Z", "service": "shipping-service", "method": "GET", "path": "/shipments", "status": 200, "duration_ms": 50}
    """
    events = LogParser.parse_text(raw_logs_partial)
    arch = ArchitectureDetector.detect(events)
    
    edges = {(e.source, e.target) for e in arch.topology}
    gateway_edges = {(e.source, e.target) for e in arch.topology if e.source == "api-gateway"}
    
    # Gateway has explicit edge to order-service
    assert ("api-gateway", "order-service") in edges, "Should have explicit edge to order-service"
    
    # Gateway should get inferred edges to remaining services (payment, inventory, shipping)
    # but NOT duplicate the explicit edge
    assert ("api-gateway", "payment-service") in edges, "Should infer edge to payment-service (gap fill)"
    assert ("api-gateway", "inventory-service") in edges, "Should infer edge to inventory-service (gap fill)"
    assert ("api-gateway", "shipping-service") in edges, "Should infer edge to shipping-service (gap fill)"
    
    # Should have exactly 4 gateway edges: 1 explicit + 3 inferred
    assert len(gateway_edges) == 4, f"Expected 4 gateway edges (1 explicit + 3 inferred), got {len(gateway_edges)}"
    
    # Scenario 2: Gateway with all explicit edges should have NO inferred edges
    raw_logs_all_explicit = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/api/v1/orders", "status": 200, "duration_ms": 35, "caller": "10.0.0.1", "downstream": "order-service"}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90, "caller": "api-gateway", "datastore": "postgres"}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "datastore": "redis", "caller": "api-gateway", "downstream": "payment-service"}
    {"ts": "2026-10-12T10:00:03Z", "service": "inventory-service", "method": "GET", "path": "/items", "status": 200, "duration_ms": 45, "caller": "api-gateway", "downstream": "inventory-service"}
    {"ts": "2026-10-12T10:00:04Z", "service": "shipping-service", "method": "GET", "path": "/shipments", "status": 200, "duration_ms": 50, "caller": "api-gateway", "downstream": "shipping-service"}
    """
    events = LogParser.parse_text(raw_logs_all_explicit)
    arch = ArchitectureDetector.detect(events)
    
    edges = {(e.source, e.target) for e in arch.topology}
    gateway_edges = {(e.source, e.target) for e in arch.topology if e.source == "api-gateway"}
    
    # Gateway has explicit edges to ALL business services
    assert ("api-gateway", "order-service") in edges
    assert ("api-gateway", "payment-service") in edges
    assert ("api-gateway", "inventory-service") in edges
    assert ("api-gateway", "shipping-service") in edges
    
    # No inferred edges should be added since all explicit edges exist
    all_possible = {("api-gateway", s) for s in ["order-service", "payment-service", "inventory-service", "shipping-service"]}
    inferred_edges = all_possible - edges
    assert len(inferred_edges) == 0, f"Expected no inferred edges when all explicit edges exist, but got: {inferred_edges}"
    
    # Scenario 3: Gateway with NO explicit edges - should get inferred edges as fallback
    raw_logs_no_explicit = """
    {"ts": "2026-10-12T10:00:00Z", "service": "api-gateway", "method": "GET", "path": "/health", "status": 200, "duration_ms": 5}
    {"ts": "2026-10-12T10:00:01Z", "service": "order-service", "method": "POST", "path": "/orders", "status": 200, "duration_ms": 90}
    {"ts": "2026-10-12T10:00:02Z", "service": "payment-service", "method": "POST", "path": "/charge", "status": 200, "duration_ms": 110, "datastore": "redis"}
    {"ts": "2026-10-12T10:00:03Z", "service": "inventory-service", "method": "GET", "path": "/items", "status": 200, "duration_ms": 45}
    {"ts": "2026-10-12T10:00:04Z", "service": "shipping-service", "method": "GET", "path": "/shipments", "status": 200, "duration_ms": 50}
    """
    events = LogParser.parse_text(raw_logs_no_explicit)
    arch = ArchitectureDetector.detect(events)
    
    edges = {(e.source, e.target) for e in arch.topology}
    gateway_edges = {(e.source, e.target) for e in arch.topology if e.source == "api-gateway"}
    
    # Gateway should get inferred edges to all business services as fallback
    assert len(gateway_edges) == 4, f"Expected 4 inferred edges when no explicit edges, got {len(gateway_edges)}: {gateway_edges}"
    for svc in ["order-service", "payment-service", "inventory-service", "shipping-service"]:
        assert ("api-gateway", svc) in edges, f"Expected inferred edge to {svc} when no explicit edges exist"


def test_no_gateway_when_no_gateway_events():
    """Test that architecture detection works when there are no gateway services."""
    raw_logs = """
{"ts": "2026-10-12T10:00:00Z", "service": "order-service", "method": "POST", "path": \"/orders\", "status\": 200, "duration_ms": 95, "caller": "api-gateway", "downstream": "payment-service", "datastore": "postgres", "msg": "created order"}
{"ts": "2026-10-12T10:00:01Z", "service": "payment-service", "method": "POST", "path": \"/charge\", "status": 200, "duration_ms": 150, "caller": "order-service", "downstream": "notification-worker", "msg": "dispatched receipt"}
{"ts": "2026-10-12T10:00:02Z", "service": "notification-worker", "method": "POST", "path": \"/notify", "status": 200, "duration_ms": 30, "caller": "payment-service", "msg": "notification sent"}
{"ts": "2026-10-12T10:00:03Z", "service": "auth-service", "method": "POST", "path": \"/verify\", "status": 200, "duration_ms": 25, "caller": "api-gateway", "msg": "token verified"}
""".strip()
    events = LogParser.parse_text(raw_logs)
    arch = ArchitectureDetector.detect(events, title="No Gateway Test")

    service_names = {s.name for s in arch.services}
    assert "order-service" in service_names
    assert "payment-service" in service_names
    assert "notification-worker" in service_names
    assert "auth-service" in service_names

    # No gateway should be detected
    gateway_services = [s for s in arch.services if s.role == "gateway"]
    assert len(gateway_services) == 0, f"Expected no gateway services, but got: {gateway_services}"

    # Verify topology edges exist between non-gateway services
    edges = {(e.source, e.target) for e in arch.topology}
    assert ("order-service", "payment-service") in edges
    assert ("payment-service", "notification-worker") in edges
