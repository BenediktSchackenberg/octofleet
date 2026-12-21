"""The CIM/WMI codes the backend decides by, one module per class, each with the vendor's doc URL. Never written from
memory: every value is looked up in the Microsoft docs (or, where a page has no table, read on a real Windows) and
pinned by tests/test_cim_codes.py against the tables as text. The agent has the same classes in
src/OctofleetAgent.Service/Cluster/Codes/. Decide by codes, never by names: a German Windows names them in German."""
