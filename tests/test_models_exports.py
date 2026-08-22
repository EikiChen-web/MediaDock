from mediadock.models import *  # noqa: F403
import mediadock.models as models


def test_models_package_exports_preserve_beta2_and_playlist_models() -> None:
    expected = {
        "AppSettings",
        "DownloadTask",
        "PlaylistAnalysisResult",
        "PlaylistEntry",
    }

    assert expected.issubset(set(models.__all__))
    assert AppSettings is models.AppSettings  # noqa: F405
    assert DownloadTask is models.DownloadTask  # noqa: F405
    assert PlaylistAnalysisResult is models.PlaylistAnalysisResult  # noqa: F405
    assert PlaylistEntry is models.PlaylistEntry  # noqa: F405
