"""The app has a lifespan, so FastAPI never calls @app.on_event / @router.on_event handlers.
Background services must be started from lifespan() - a handler registered the old way would
silently never run (the screen/shell session cleanup, the node health monitor and the report
scheduler did not run at all before)."""
import inspect
import unittest


class StartupHooksTest(unittest.TestCase):
    def test_no_event_handlers_that_would_be_ignored(self):
        from main import app
        self.assertIsNotNone(app.router.lifespan_context)
        self.assertEqual(app.router.on_startup, [], "on_event('startup') handlers never run with lifespan=")
        self.assertEqual(app.router.on_shutdown, [], "on_event('shutdown') handlers never run with lifespan=")

    def test_lifespan_starts_and_stops_the_background_services(self):
        import main
        src = inspect.getsource(main.lifespan)
        start, stop = src.split("yield", 1)
        for call in ("screen_session_manager.start()", "shell_session_manager.start()",
                     "node_health_monitor_task()", "reports_startup()"):
            self.assertIn(call, start)
        for call in ("screen_session_manager.stop()", "shell_session_manager.stop()",
                     "node_health_task.cancel()", "reports_shutdown()"):
            self.assertIn(call, stop)


if __name__ == "__main__":
    unittest.main()
