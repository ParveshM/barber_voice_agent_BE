"""Queue module: barbers, services, customers, queue entries, callbacks.

The only module that touches the database. Its public interface for other modules
is `app.queue.service` (added in M1); nothing outside this package imports its
models, repository or rules directly.
"""
