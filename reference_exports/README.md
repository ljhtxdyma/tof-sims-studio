# TOF-DR Reference Exports

本目录约定人工从 PHI TOF-DR 导出的对照结果，用于验证 Studio，而不是作为产品输入数据库。

推荐结构：

```text
reference_exports/
  <RAW 文件 stem>/
    total_spectrum/          # total spectrum
    tic/
    ion_images/
    roi/
    depth_profiles/
    reports/
```

当前回归基准覆盖 `009_TOF_Pos_Sample_led-Sapphire` 与
`008_TOF_Pos_Sample_led-Sapphire`；对应导出应放在同名子目录中。

建议保留可复核的原始导出（其中并非全部由自动 pipeline 比较）：

- 总谱 ASC/CSV/TXT；
- TIC 和已知质量窗离子图；
- ROI mask 与 ROI 谱；
- 深度 TXT/DAT/CSV；
- 原始报告或截图作为人工核对辅助。

不要在未决定存储策略前提交大型专有导出。真实 RAW 和已有同目录 `~pb1.asc/.txt/.dat` 对照通常保存在本机 `Examples/`。

运行带参考根的分析：

```powershell
.\.venv\Scripts\python.exe -m tof_sims_studio analyze Examples\009_TOF_Pos_Sample_led-Sapphire.raw --out .validation\reference_run --reference-root reference_exports
```

当 `reference_exports/<RAW stem>/` 存在时，pipeline 会尝试写入 `qc/reference_comparison.json`。当前自动比较只读取：

- `total_spectrum/` 中首个 `.csv` 或 `.txt`；
- `depth_profiles/` 中首个 `.csv` 或 `.txt`；
- `tic/` 中首个 PNG/TIFF/JPEG 图像。

自动比较目前不发现 ASC/DAT，也不比较 ROI 或离子图。没有可比较文件、超过阈值或读取失败必须表现为明确状态/警告，而不能静默算作通过。

解析级的严格 ASC/TXT/DAT 对照由 `tests/test_validation/` 和 `docs/phi_raw_format_forensics.md` 记录。
