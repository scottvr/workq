"""Tests for workq. The update check is off except in its own tests."""
import os

os.environ["WORKQ_NO_UPDATE_CHECK"] = "1"
