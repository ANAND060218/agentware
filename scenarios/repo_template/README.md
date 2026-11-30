# AegisOps Compatible Repository

This is a template for connecting a Python repository to AegisOps.

## Required Files

1. **requirements.txt** or **pyproject.toml** - Python dependencies
2. **.aegis.yml** - AegisOps configuration (optional but recommended)
3. **tests/** directory or test files - For the agent to verify fixes

## Quick Start

1. Copy these files to your repository
2. Add your dependencies to `requirements.txt`
3. Write tests in the `tests/` directory
4. Connect your repo in the AegisOps UI

## Repository Limits

- Maximum 500 files
- Maximum 20 MB total size
- No symlinks
- No submodules
- Only Python projects supported