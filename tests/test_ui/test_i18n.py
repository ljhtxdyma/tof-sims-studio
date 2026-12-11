from tof_sims_studio.ui.i18n import (
    AMBIGUOUS_REVERSE_KEYS,
    _ZH_CN,
    normalize_language,
    source_text,
    translate,
)


def test_translate_core_chrome_to_simplified_chinese():
    assert translate("File", "zh_CN") == "文件"
    assert translate("Run Console", "zh_CN") == "运行控制台"
    assert translate("Calibrated total spectrum", "zh_CN") == "校准后的总质量谱"
    assert "�" not in translate("Simplified Chinese", "zh_CN")


def test_translate_round_trips_localized_source_text():
    assert source_text("运行控制台") == "Run Console"
    assert translate("运行控制台", "en") == "Run Console"


def test_ambiguous_translation_never_resolves_to_a_wrong_source():
    """Several English sources share one Chinese value ("File"/"Files" -> 文件).

    Resolving such a value to an arbitrary source would show a different label
    than the caller asked for, so it must stay unresolved instead.
    """
    for source, translated in _ZH_CN.items():
        assert source_text(translated) in (source, translated), (source, translated)

    assert translate("File", "zh_CN") in AMBIGUOUS_REVERSE_KEYS
    assert source_text(translate("File", "zh_CN")) == translate("File", "zh_CN")


def test_depth_axis_reset_message_is_registered():
    source = "Depth axis reset to sputter time / cycle"
    assert translate(source, "zh_CN") != source
    assert translate(translate(source, "zh_CN"), "en") == source


def test_unknown_translation_falls_back_to_source():
    assert translate("New Platform Feature", "zh_CN") == "New Platform Feature"
    assert normalize_language("zh-Hans") == "zh_CN"
