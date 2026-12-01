"""D1 data access and transaction boundaries for the receiving application."""
from functools import wraps
import os

import streamlit as st


def backend_name():
    value = os.environ.get("GRN_DATA_BACKEND")
    if value is None:
        try:
            value = st.secrets.get("database", {}).get("backend", "d1")
        except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
            value = "d1"
    value = value.strip().lower()
    if value != "d1":
        raise ValueError("This version uses D1 only. Set database.backend to d1.")
    return value


def _backend():
    backend_name()
    import d1_backend
    return d1_backend


def __getattr__(name):
    return getattr(_backend(), name)


def transaction():
    return _backend().transaction()


def transactional(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with transaction():
            return fn(*args, **kwargs)
    return wrapped
