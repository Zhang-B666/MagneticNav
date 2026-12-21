@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo 正在运行磁航仿真工作台全栈前端实测与压力测试套件...
node tools\qa_suite.mjs --url http://127.0.0.1:8766 --stress 30 --out output\qa_report
echo.
echo 报告位置: output\qa_report.md 和 output\qa_report.json
pause
