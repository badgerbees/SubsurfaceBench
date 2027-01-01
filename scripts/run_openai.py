"""Compatibility entry point for the original OpenAI runner path."""

import sys

from harness import openai_runner

if __name__ == "__main__":
    openai_runner.main()
else:
    sys.modules[__name__] = openai_runner
