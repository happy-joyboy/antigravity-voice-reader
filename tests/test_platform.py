import json
from pathlib import Path

from voice_reader.hook_stop import find_latest_model_reply
from voice_reader.platform_utils import (
    detached_popen_kwargs,
    file_lock,
    get_runtime_dir,
    get_venv_python,
)


def test_runtime_dir_and_venv_python(tmp_path: Path):
    rt = get_runtime_dir()
    assert rt.exists() and rt.is_dir()
    py = get_venv_python(tmp_path)
    assert py.name in ("python", "python.exe")


def test_detached_popen_kwargs():
    kw = detached_popen_kwargs()
    assert kw.get("close_fds") is True
    assert ("start_new_session" in kw) or ("creationflags" in kw)


def test_file_lock(tmp_path: Path):
    lock_file = tmp_path / "test.lock"
    with file_lock(lock_file):
        assert lock_file.exists()


def test_find_latest_model_reply_handles_truncated(tmp_path: Path):
    short_t = tmp_path / "transcript.jsonl"
    full_t = tmp_path / "transcript_full.jsonl"
    short_t.write_text(
        "\n".join(
            [
                json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "hi"}),
                json.dumps(
                    {
                        "step_index": 1,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "content": "short...",
                        "truncated_fields": ["content"],
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    full_t.write_text(
        json.dumps({"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "full reply text"}) + "\n",
        encoding="utf-8",
    )
    step, content = find_latest_model_reply(short_t)
    assert step == 1
    assert content == "full reply text"
