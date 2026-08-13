# VibeForge Test Suite

This directory contains unit tests for the VibeForge framework.

## Running Tests

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=vibeforge

# Run specific test file
pytest tests/test_config.py

# Run with verbose output
pytest -v
```

## Test Structure

- `test_config.py` - Configuration loading tests
- `test_state.py` - State management tests
- `test_providers.py` - LLM provider tests
- `test_conditions.py` - Workflow routing tests
- `test_storage.py` - File storage tests
- `test_agents.py` - Agent implementation tests

## Writing Tests

Use pytest fixtures for common setup:

```python
@pytest.fixture
def temp_storage():
    with tempfile.TemporaryDirectory() as tmpdir:
        yield FileStorage(tmpdir)
```

Mock external dependencies:

```python
from unittest.mock import MagicMock, patch

@patch('vibeforge.providers.router.ChatOpenAI')
def test_something(mock_chat):
    mock_chat.return_value = MagicMock()
    # test code
```
