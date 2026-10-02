from tof_sims_studio.ui.i18n import normalize_language, source_text, translate


def test_translate_core_chrome_to_simplified_chinese():
    assert translate("File", "zh_CN") == "文件"
    assert translate("Run Console", "zh_CN") == "运行控制台"
    assert translate("Calibrated total spectrum", "zh_CN") == "校准后的总质量谱"
    assert "�" not in translate("Simplified Chinese", "zh_CN")


def test_translate_round_trips_localized_source_text():
    assert source_text("文件") == "File"
    assert translate("文件", "en") == "File"


def test_unknown_translation_falls_back_to_source():
    assert translate("New Platform Feature", "zh_CN") == "New Platform Feature"
    assert normalize_language("zh-Hans") == "zh_CN"
