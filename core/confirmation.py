import sys


def confirm(prompt: str = "Apply this configuration?") -> bool:
    """Prompt user for confirmation.

    Prints the exact format:
        <prompt>

        [y/N]:
    Returns True only for 'y' or 'Y'. Empty input, EOF, or Ctrl+C returns False.
    """
    try:
        print()
        print(prompt)
        print()
        choice = input("[y/N]: ").strip()
        print()
        return choice.lower() == "y"
    except (EOFError, KeyboardInterrupt):
        print()
        return False