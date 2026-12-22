param([Parameter(ValueFromRemainingArguments=$true)]$ArgsList)
$ErrorActionPreference = "Stop"
$Dir = Split-Path -Parent $MyInvocation.MyCommand.Path
python "$Dir\install.py" @ArgsList
