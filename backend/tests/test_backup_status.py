from django.test import override_settings

from apps.core.views import _backup_status


def test_offsite_configured_false_without_ctl_dir(tmp_path):
    with override_settings(BACKUP_CTL_DIR=str(tmp_path / "does-not-exist")):
        assert _backup_status()["offsite_configured"] is False


def test_offsite_configured_false_without_flag_file(tmp_path):
    with override_settings(BACKUP_CTL_DIR=str(tmp_path)):
        assert _backup_status()["offsite_configured"] is False


def test_offsite_configured_true_when_backup_container_wrote_the_flag(tmp_path):
    # Mirrors deploy/backup/backup.sh writing "true"/"false" to offsite_configured at startup,
    # based on whether SPACES_BUCKET is set -- the backend itself never sees that secret.
    (tmp_path / "offsite_configured").write_text("true")
    with override_settings(BACKUP_CTL_DIR=str(tmp_path)):
        assert _backup_status()["offsite_configured"] is True


def test_offsite_configured_false_when_backup_container_wrote_false(tmp_path):
    (tmp_path / "offsite_configured").write_text("false")
    with override_settings(BACKUP_CTL_DIR=str(tmp_path)):
        assert _backup_status()["offsite_configured"] is False
