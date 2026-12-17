"""Conversation with OpenAI's GPT-Live (one model hears, thinks and speaks at once).

The phone (later the Raspberry Pi) connects its mic and speaker to GPT-Live with WebRTC.
This PC keeps the API key: it receives the phone's WebRTC offer and asks OpenAI for the
session (`openai_live.create_session`). Faces decide when to connect and to whom Mochi talks
(`manager.LiveManager`); each person's way of speaking is kept in `levels`; teenagers'
conversations are watched with `safety`.
"""
