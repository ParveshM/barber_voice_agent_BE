"""Voice module: agent, tools, speech (STT/TTS), pipeline, telephony.

Never touches the database. Reads and changes the queue only by calling
`app.queue.service`, so it can later move into its own service if needed.
"""
