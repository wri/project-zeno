"""Zeno's analysis chain as an MCP server: pick_aoi, pick_dataset, pull_data
and generate_insights.

The agent calls these tools over MCP like any other client. A tool writes
no agent state: it returns the message for the model as text content and
the values the frontend shows as structured content. The tools write the
pulls and the insights to the database, as the user of the request.
"""
