"""Compatibility entry point for the original prediction runner path."""

from harness.boreye_adapters import (
    COVERAGE_STATUS as COVERAGE_STATUS,
    call_mcp_screen as call_mcp_screen,
    from_boreye as from_boreye,
    mcp_session as mcp_session,
    run_mcp as run_mcp,
    run_rest as run_rest,
    scoped_screen as scoped_screen,
    screen_args as screen_args,
)
from harness.run_predictions import main as main

if __name__ == "__main__":
    main()
