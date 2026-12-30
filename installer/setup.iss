; The installer. Build it with installer\build.ps1, which passes the version.
; Everything that is more than asking questions is done by the program itself: see wow_run_reports\install.py.
;
; For an installation without questions: /VERYSILENT /SUPPRESSMSGBOXES
;   /CONFIGFILE=path   first settings, in the form of config.example.json
;   /RELAUNCH=1        start the program afterwards (used by its own updates)

#ifndef AppVersion
  #error Use installer\build.ps1
#endif
#define AppName "WoW run reports"
#define AppExe "WoWRunReports.exe"

[Setup]
AppId={{6E0B2C57-3E0B-4C8B-9B0C-6C1B7F0D7A35}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Mayfair Labs
AppPublisherURL=https://github.com/frankzotynia10/wow-run-reports
VersionInfoVersion={#AppVersion}
DefaultDirName={userpf}\{#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=force
RestartApplications=no
SourceDir=..
OutputDir=dist
OutputBaseFilename=WoW-run-reports-setup-{#AppVersion}
SetupIconFile=wow_run_reports\brand\app.ico
UninstallDisplayIcon={app}\{#AppExe}
WizardStyle=modern
WizardImageFile=installer\wizard.png
WizardSmallImageFile=installer\wizard-small.png
Compression=lzma2
SolidCompression=yes

[Tasks]
Name: signin; Description: "Start {#AppName} when I sign in to Windows"

[InstallDelete]
; Files of the last version that this one no longer has.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "build\app\WoWRunReports\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "tray"; Comment: "Posts a review after each dungeon run"
Name: "{userprograms}\Review latest run"; Filename: "{app}\{#AppExe}"; Parameters: "run-now"; Comment: "Reviews the latest dungeon run now"

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "tray"; Description: "Start {#AppName}"; Flags: postinstall nowait skipifsilent; Check: IsSetUp

[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunName = 'WoWRunReports';

var
  OldFolder, OldShortcut: String;
  HasSettings, SetUpDone, WasStopped: Boolean;
  FolderPage: TInputDirWizardPage;
  WebhookPage: TInputQueryWizardPage;
  ResultPage: TOutputMsgMemoWizardPage;

function UserData: String;
begin
  Result := ExpandConstant('{localappdata}\{#AppName}');
end;

{ The setup from before 1.0.0 ran from a git clone, started by a shortcut in the Startup folder. This only decides which
  pages to show. The program reads the shortcut again by itself. }
procedure FindOldSetup;
var
  Shell: Variant;
begin
  OldShortcut := ExpandConstant('{userstartup}\WoW run reports.lnk');
  if not FileExists(OldShortcut) then
    OldShortcut := ''
  else
    try
      Shell := CreateOleObject('WScript.Shell');
      OldFolder := Shell.CreateShortcut(OldShortcut).WorkingDirectory;
      if not FileExists(AddBackslash(OldFolder) + 'wrr.py') then
        OldFolder := '';
    except
      OldFolder := '';
    end;
end;

procedure InitializeWizard;
begin
  HasSettings := FileExists(UserData + '\config.json');
  FindOldSetup;
  if (OldFolder <> '') and not HasSettings then
    CreateOutputMsgPage(wpWelcome, 'Your current setup', 'It is taken over, so there is nothing to fill in.',
      'The run review watcher already runs on this computer, from this folder:' + #13#10 + #13#10 + OldFolder + #13#10 + #13#10 +
      'It is stopped, and its settings, waiting reviews, history and changed rules are copied to the installed program. ' +
      'If it is making a review right now, the installation waits until that is done. The folder itself is left as it is.');

  FolderPage := CreateInputDirPage(wpWelcome, 'Combat log folder', 'Where does the game keep its combat logs?',
    'This is the Logs folder of World of Warcraft: Forever. The logs are only read, never changed.', False, '');
  FolderPage.Add('');
  FolderPage.Values[0] := 'D:\battle.net\World of Warcraft\_forever_\Logs';

  WebhookPage := CreateInputQueryPage(FolderPage.ID, 'Discord webhook', 'Where should the reviews be posted?',
    'In Discord, open the settings of the channel, then Integrations, then Webhooks. Create one and copy its address.' + #13#10 +
    'Anyone who has the address can post in the channel, so it stays hidden here and is only saved on this computer.');
  WebhookPage.Add('Webhook address:', True);

  ResultPage := CreateOutputMsgMemoPage(wpInstalling, 'Checks', 'Is everything there that the reviews need?',
    'A line with PROBLEM says what to do. You can do that later: the program picks it up by itself.', '');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  if (PageID = FolderPage.ID) or (PageID = WebhookPage.ID) then
    Result := WizardSilent or HasSettings or (OldFolder <> '')
  else if PageID = wpSelectTasks then
    Result := HasSettings
  else if PageID = ResultPage.ID then
    Result := WizardSilent or (ResultPage.RichEditViewer.Lines.Count = 0);
end;

function IsWebhook(Address: String): Boolean;
begin
  Result := (Pos(' ', Address) = 0) and (Pos('/webhooks/', Address) > 0) and
    ((Pos('https://discord.com/', Address) = 1) or (Pos('https://discordapp.com/', Address) = 1) or
     (Pos('https://ptb.discord.com/', Address) = 1) or (Pos('https://canary.discord.com/', Address) = 1));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if WizardSilent then
    Exit;
  if (CurPageID = FolderPage.ID) and not DirExists(FolderPage.Values[0]) then
    Result := MsgBox('This folder does not exist (yet). Use it anyway?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES
  else if (CurPageID = WebhookPage.ID) and not IsWebhook(Trim(WebhookPage.Values[0])) then
  begin
    MsgBox('That is not a Discord webhook address. It starts with https://discord.com/api/webhooks/', mbError, MB_OK);
    Result := False;
  end;
end;

{ Stops the installed program. It ends a report that is being written, and makes it after the next start. }
function StopProgram: Boolean;
var
  Code: Integer;
begin
  Result := True;
  if FileExists(ExpandConstant('{app}\wrr.exe')) then
    if Exec(ExpandConstant('{app}\wrr.exe'), 'stop --wait 240', '', SW_HIDE, ewWaitUntilTerminated, Code) then
      Result := Code = 0;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if StopProgram then
    WasStopped := FileExists(ExpandConstant('{app}\{#AppExe}'))
  else
    Result := '{#AppName} did not stop. Quit it from its icon near the clock, then try again.';
end;

procedure SetUp;
var
  Answers: TArrayOfString;
  AnswersFile, Text: String;
  Code, I: Integer;
begin
  { A file, because a command line would end up in the setup log. The program wipes it at once. }
  AnswersFile := ExpandConstant('{tmp}\answers.txt');
  SetArrayLength(Answers, 6);
  Answers[0] := 'old_shortcut=' + OldShortcut;
  Answers[1] := 'config_file=' + ExpandConstant('{param:CONFIGFILE}');
  Answers[2] := 'log_dir=' + FolderPage.Values[0];
  Answers[3] := 'webhook=' + Trim(WebhookPage.Values[0]);
  if not HasSettings then
  begin
    if WizardIsTaskSelected('signin') then
      Answers[4] := 'sign_in=1'
    else
      Answers[4] := 'sign_in=0';
    if not WizardSilent then
      Answers[5] := 'first=1';
  end;
  if not SaveStringsToUTF8File(AnswersFile, Answers, False) then
    Text := 'The answers could not be passed on to the program.'
  else if not Exec(ExpandConstant('{app}\wrr.exe'), 'setup "' + AnswersFile + '"', '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Text := 'The program could not be started: ' + SysErrorMessage(Code)
  else
  begin
    LoadStringsFromFile(AnswersFile, Answers);
    for I := 0 to GetArrayLength(Answers) - 1 do
      Text := Text + Answers[I] + #13#10;
    SetUpDone := Code = 0;
    if not SetUpDone and (Text = '') then
      Text := 'The program stopped with code ' + IntToStr(Code) + '.';
  end;
  DeleteFile(AnswersFile);
  if SetUpDone then
    ResultPage.RichEditViewer.Lines.Text := Text
  else
  begin
    Log('The settings could not be made: ' + Text);
    SuppressibleMsgBox('The program is installed, but not set up:' + #13#10 + #13#10 + Text, mbError, MB_OK, IDOK);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    WizardForm.StatusLabel.Caption := 'Setting up. If the old watcher is making a review, this waits until that is done.';
    WizardForm.FilenameLabel.Caption := '';
    SetUp;
    WasStopped := ExpandConstant('{param:RELAUNCH|0}') = '1';
  end;
end;

function IsSetUp: Boolean;
begin
  Result := SetUpDone;
end;

function GetCustomSetupExitCode: Integer;
begin
  if SetUpDone then
    Result := 0
  else
    Result := 10;
end;

procedure DeinitializeSetup;
var
  Code: Integer;
begin
  { After an update, and also when an installation broke off: the watcher must not stay stopped. }
  if WasStopped then
    Exec(ExpandConstant('{app}\{#AppExe}'), 'tray', '', SW_SHOWNORMAL, ewNoWait, Code);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    if not StopProgram then
    begin
      SuppressibleMsgBox('{#AppName} did not stop. Quit it from its icon near the clock, then try again.', mbError, MB_OK, IDOK);
      Abort;
    end;
    RegDeleteValue(HKCU, RunKey, RunName);
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    DelTree(UserData + '\updates', True, True, True);
    if DirExists(UserData) and not UninstallSilent then
      if MsgBox('Also delete your settings, history and own rules?' + #13#10 + #13#10 +
                'Choose No to keep them for a later installation. They include the Discord webhook address.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(UserData, True, True, True);
  end;
end;
