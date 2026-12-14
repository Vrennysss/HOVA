; Установщик HOVA (Inno Setup 6). Сборка: build.ps1 передаёт версию: ISCC /DAppVersion=0.5.0 installer\hova.iss
#define AppName "HOVA"
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

; Драйверы (необязательная установка): файлы лежат в installer\drivers\qlogic и installer\drivers\hpe (см. README.txt там же).
; Компонент появляется в установщике, только если в папке есть хотя бы один .inf.
#define HaveQ 0
#define HaveH 0
#define _h FindFirst(SourcePath + "drivers\qlogic\*.inf", 0)
#if _h
  #undef HaveQ
  #define HaveQ 1
  #expr FindClose(_h)
#endif
#define _h2 FindFirst(SourcePath + "drivers\hpe\*.inf", 0)
#if _h2
  #undef HaveH
  #define HaveH 1
  #expr FindClose(_h2)
#endif

[Setup]
AppId={{B3F1C2A4-6E7D-4C58-9A0B-2D1E5F7A8C90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=HOVA - find, collect, save
DefaultDirName={autopf}\HOVA
DefaultGroupName=HOVA
DisableProgramGroupPage=yes
OutputDir=..\dist\installer
OutputBaseFilename=HOVA-Setup-{#AppVersion}
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\HOVA.exe
SetupIconFile=..\assets\hova.ico
VersionInfoVersion={#AppVersion}
VersionInfoDescription=HOVA - find, collect, save
; запущенная программа: установщик предложит её закрыть
AppMutex=HOVA_Running
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Types]
Name: "full"; Description: "Обычная установка (без драйверов)"
Name: "custom"; Description: "Выборочная (можно добавить драйверы)"; Flags: iscustom

[Components]
Name: "app"; Description: "HOVA"; Types: full custom; Flags: fixed
#if HaveQ
Name: "drv_qlogic"; Description: "Драйвер FC-адаптера QLogic QLE2560 (Marvell)"; Types: custom
#endif
#if HaveH
Name: "drv_hpe"; Description: "Драйвер ленточного привода HPE StoreEver Ultrium"; Types: custom
#endif

[Tasks]
Name: "desktopicon"; Description: "Значок на рабочем столе"; Flags: unchecked

[Files]
Source: "..\dist\app\HOVA\*"; DestDir: "{app}"; Components: app; Flags: recursesubdirs ignoreversion
Source: "..\dist\tape_diag.exe"; DestDir: "{app}\tools"; Components: app; Flags: ignoreversion
Source: "..\CHANGELOG.md"; DestDir: "{app}"; Components: app; Flags: ignoreversion
#if HaveQ
Source: "drivers\qlogic\*"; DestDir: "{app}\drivers\qlogic"; Components: drv_qlogic; Flags: recursesubdirs ignoreversion
#endif
#if HaveH
Source: "drivers\hpe\*"; DestDir: "{app}\drivers\hpe"; Components: drv_hpe; Flags: recursesubdirs ignoreversion
#endif
; установщик кладёт свою копию в папку данных: мастер «Копии каталога» берёт её для флешек (HOVA-Setup-X.Y.Z.exe)
Source: "{srcexe}"; DestDir: "{commonappdata}\HOVA\installer"; DestName: "HOVA-Setup-{#AppVersion}.exe"; Components: app; Flags: external ignoreversion

[Dirs]
; данные (каталог, настройки, журналы) живут отдельно от программы и переживают обновление
Name: "{commonappdata}\HOVA"; Permissions: users-modify

[Icons]
Name: "{group}\HOVA"; Filename: "{app}\HOVA.exe"
Name: "{group}\Диагностика привода"; Filename: "{app}\tools\tape_diag.exe"
Name: "{group}\Папка данных HOVA"; Filename: "{commonappdata}\HOVA"
Name: "{autodesktop}\HOVA"; Filename: "{app}\HOVA.exe"; Tasks: desktopicon

[Run]
; драйверы ставятся штатным pnputil (Windows 10 / Server 2016 и новее); перезагрузка нужна не всегда
#if HaveQ
Filename: "{sys}\pnputil.exe"; Parameters: "/add-driver ""{app}\drivers\qlogic\*.inf"" /subdirs /install"; StatusMsg: "Установка драйвера QLogic FC..."; Flags: runhidden waituntilterminated; Components: drv_qlogic
#endif
#if HaveH
Filename: "{sys}\pnputil.exe"; Parameters: "/add-driver ""{app}\drivers\hpe\*.inf"" /subdirs /install"; StatusMsg: "Установка драйвера ленточного привода HPE..."; Flags: runhidden waituntilterminated; Components: drv_hpe
#endif
Filename: "{app}\HOVA.exe"; Description: "Запустить HOVA"; Flags: nowait postinstall skipifsilent

[Code]
{ Не обновлять и не ставить, пока идёт запись, проверка или другая операция с лентой. }
function InitializeSetup(): Boolean;
begin
  Result := True;
  if CheckForMutexes('HOVA_JobRunning') then
  begin
    MsgBox('Сейчас идёт операция с лентой (запись, проверка или восстановление). ' +
           'Дождитесь её завершения и запустите установку снова.', mbError, MB_OK);
    Result := False;
  end;
end;

{ Удаление программы не трогает данные, если пользователь не попросит. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if DirExists(ExpandConstant('{commonappdata}\HOVA')) then
      if MsgBox('Удалить также данные HOVA (каталог, настройки, журналы, копии каталога)?' + #13#10 +
                'Если вы собираетесь поставить программу заново, ответьте «Нет».',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(ExpandConstant('{commonappdata}\HOVA'), True, True, True);
  end;
end;
