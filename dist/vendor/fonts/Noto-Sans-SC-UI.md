# Noto Sans SC UI

本目录的 `noto-sans-sc-ui.woff2` 是 Noto Sans SC 2.004-H2 的简体中文横排界面子集。原字体与子集均按 [SIL Open Font License 1.1](./OFL-Noto-Sans-SC.txt) 分发。完整版权声明及许可随包保留。

原始文件取自 Google Fonts 仓库，固定在提交 `a85815a42757630ce188fdad368c2dfc444d4773`。可核对[原字体](https://raw.githubusercontent.com/google/fonts/a85815a42757630ce188fdad368c2dfc444d4773/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf)、[字体元数据](https://raw.githubusercontent.com/google/fonts/a85815a42757630ce188fdad368c2dfc444d4773/ofl/notosanssc/METADATA.pb)和[原许可](https://raw.githubusercontent.com/google/fonts/a85815a42757630ce188fdad368c2dfc444d4773/ofl/notosanssc/OFL.txt)。原字体的 SHA-256 校验值为 `a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da`。

子集保留字重 400 至 700，默认字重 400。收录工作台静态界面汉字、GB 2312 一级汉字、中日韩标点、全角符号及部分数学符号。半角拉丁字母与数字由独立西文字体显示。用户输入的生僻字和少数图标仍需系统字体回退。字库用于离线显示，应用运行时无需联网。

若更改中文界面，在项目根目录运行 `python tools/subset_ui_fonts.py --check` 可离线核对覆盖范围与字重。重建时使用 Python、FontTools 和 Brotli 或 brotlicffi，运行 `python tools/subset_ui_fonts.py`。如已下载上述原字体和 `OFL.txt`，可加 `--source-dir` 指定两份原文件所在目录。
