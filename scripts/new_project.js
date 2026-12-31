// 线灵 · 正确新建工程（按 lceda-pro 官方 CLI 指南 8.2 / 9.5.1 的流程）
//
// 关键点（踩过坑）：
//   1. createProject 只建索引，不建任何文档；首次 openProject 时编辑器自动生成默认的
//      Board1 / Schematic1 / P1 / PCB1 / Panel1，**不要再手动 createSchematic/createPcb/createBoard**，
//      否则工程树里会留下重复/悬空引用（default_sheet 指向已删页等）。
//   2. 创建后必须 openProject + waitForReady，并轮询 getCurrentProjectInfo 直到默认文档进树。
//   3. 半离线模式下工程落盘到 APP_PROJECT_DIR[0]/<friendlyName>/<friendlyName>.eprj3
//      （本机 APP_PROJECT_DIR[0] = D:\电气应用软件\PCB）。
//      **不要事后手工移动工程目录**：EDA 的本地工程索引（web.db 的 db_paths）仍指向旧路径，
//      点「最近工程」会报「打开工程失败，database not exists」。
//      要换位置就把新目录加进 config.json 的 APP_PROJECT_DIR，或在 GUI 里用工程管理移动。
//   4. 新建后先 save 一次各文档，确认磁盘上出现 .eprj3 / sch / pcb / panel 目录。
//
// 用法：
//   lceda-pro open
//   lceda-pro invoke --session <S> --code-file scripts/new_project.js \
//     --args '{"friendlyName":"MyBoard","projectName":"my-board","description":"..."}'
//   lceda-pro session close --session <S> --destroy
const a = (typeof __CLI__ !== 'undefined' && __CLI__ && __CLI__.args) || {};
const friendlyName = a.friendlyName;
const projectName = a.projectName;
if (!friendlyName || !projectName) {
  throw new Error('need --args {"friendlyName":"...","projectName":"..."} (projectName: a-zA-Z0-9-)');
}
const description = a.description || '';

// 1. 建工程（只建索引；eprj3 文件夹格式）
const uuid = await eda.dmt_Project.createProject(
  friendlyName,
  projectName,
  undefined, // 个人
  undefined, // 根目录
  description,
  undefined,
  'eprj3',
);
if (!uuid) throw new Error('createProject returned undefined');

// 2. 打开 → 等默认文档生成进树
await eda.dmt_Project.openProject(uuid);
await eda.dmt_Project.waitForReady(uuid);
let board;
for (let i = 0; i < 60 && !board; i++) {
  const p = await eda.dmt_Project.getCurrentProjectInfo();
  board = (p && p.data ? p.data : []).find(
    (d) => d.schematic && d.schematic.page && d.schematic.page.length && d.pcb,
  );
  if (!board) await new Promise((r) => setTimeout(r, 500));
}
if (!board) throw new Error('project tree not ready (no default board/schematic/pcb)');

// 3. 让编辑器把默认文档落盘
try { await eda.sch_Document.save(); } catch (e) {}
try { await eda.pcb_Document.save(); } catch (e) {}

return {
  uuid,
  friendlyName,
  projectName,
  board: board.name,
  schematic: board.schematic.name,
  page: board.schematic.page[0].uuid,
  pcb: board.pcb.uuid,
  projectsPaths: await eda.sys_FileSystem.getProjectsPaths(),
};
