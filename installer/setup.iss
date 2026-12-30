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
#define AppUrl "https://github.com/frankzotynia10/wow-run-reports"

[Setup]
AppId={{6E0B2C57-3E0B-4C8B-9B0C-6C1B7F0D7A35}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Mayfair Labs
AppPublisherURL={#AppUrl}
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
; The last version is set aside until every file of this one is there. If that does not work out, it is put back.
Type: filesandordirs; Name: "{app}\old"; AfterInstall: SetAside

[Files]
Source: "build\app\WoWRunReports\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "tray"; Comment: "Posts a review after each dungeon run"
Name: "{userprograms}\Review latest run"; Filename: "{app}\{#AppExe}"; Parameters: "run-now"; Comment: "Reviews the latest dungeon run now"

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "tray"; Description: "Start {#AppName}"; Flags: postinstall nowait skipifsilent; Check: IsSetUp

[UninstallDelete]
; Only there if the computer went off during an update.
Type: filesandordirs; Name: "{app}\old"

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6E0B2C57-3E0B-4C8B-9B0C-6C1B7F0D7A35}_is1';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunName = 'WoWRunReports';

var
  OldFolder, OldShortcut: String;
  HasSettings, IsUpdate, SetUpDone, WasStopped, IsAside: Boolean;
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
  { Without the program itself, the settings are what an earlier installation left behind when it was removed. That also
    removed the start at sign-in, so it is asked again. }
  IsUpdate := HasSettings and RegKeyExists(HKCU, UninstallKey);
  FindOldSetup;
  if (OldFolder <> '') and not HasSettings then
    CreateOutputMsgPage(wpWelcome, 'Your current setup', 'It is taken over, so there is nothing to fill in.',
      'The run review watcher already runs on this computer, from this folder:' + #13#10 + #13#10 + OldFolder + #13#10 + #13#10 +
      'It is stopped, and its settings, waiting reviews, history and changed rules are copied to the installed program. ' +
      'The shortcut "Review latest run" in it will open the installed program, so a Stream Deck button keeps working. ' +
      'If it is making a review right now, the installation waits until that is done. Nothing else in the folder is changed.');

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
    Result := IsUpdate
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

{ Stops the installed program. It ends a report that is being written, and makes it after the next start. Only 3 means
  that it did not stop: a program that is broken gives another number, and must not be in the way of its own repair. }
function StopProgram: Boolean;
var
  Code: Integer;
begin
  Result := True;
  if FileExists(ExpandConstant('{app}\wrr.exe')) then
    if Exec(ExpandConstant('{app}\wrr.exe'), 'stop --wait 240', '', SW_HIDE, ewWaitUntilTerminated, Code) then
      Result := Code <> 3;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if StopProgram then
    WasStopped := FileExists(ExpandConstant('{app}\{#AppExe}'))
  else
    Result := '{#AppName} did not stop. Quit it from its icon near the clock, then try again.';
end;

{ Moves the parts of the program from one folder to another. A part that is not there is skipped. }
function MoveProgram(Source, Target: String): Boolean;
var
  Parts: TArrayOfString;
  I: Integer;
begin
  Result := True;
  Parts := ['_internal', '{#AppExe}', 'wrr.exe'];
  for I := 0 to GetArrayLength(Parts) - 1 do
    if FileExists(Source + '\' + Parts[I]) or DirExists(Source + '\' + Parts[I]) then
    begin
      DelTree(Target + '\' + Parts[I], True, True, True);
      if not RenameFile(Source + '\' + Parts[I], Target + '\' + Parts[I]) then
        Result := False;
    end;
end;

procedure SetAside;
var
  Old: String;
begin
  Old := ExpandConstant('{app}\old');
  if not FileExists(ExpandConstant('{app}\{#AppExe}')) then
    Exit;
  IsAside := True;
  if not ForceDirectories(Old) or not MoveProgram(ExpandConstant('{app}'), Old) then
    RaiseException('The files of the last version are in use. Close everything that uses them, then try again.');
end;

procedure SetUp;
var
  Answers, Lines: TArrayOfString;
  AnswersFile, ResultFile, Text: String;
  Code, I: Integer;
begin
  { A file, because a command line would end up in the setup log. The program empties it at once. What it has to say comes
    in another file: the answers hold the webhook address, so they are never read back. }
  AnswersFile := ExpandConstant('{tmp}\answers.txt');
  ResultFile := ExpandConstant('{tmp}\result.txt');
  SetArrayLength(Answers, 7);
  Answers[0] := 'old_shortcut=' + OldShortcut;
  Answers[1] := 'config_file=' + ExpandConstant('{param:CONFIGFILE}');
  Answers[2] := 'log_dir=' + FolderPage.Values[0];
  Answers[3] := 'webhook=' + Trim(WebhookPage.Values[0]);
  Answers[4] := 'button=' + ExpandConstant('{userprograms}\Review latest run.lnk');
  if not IsUpdate then
  begin
    if WizardIsTaskSelected('signin') then
      Answers[5] := 'sign_in=1'
    else
      Answers[5] := 'sign_in=0';
    if not WizardSilent then
      Answers[6] := 'first=1';
  end;
  try
    if not SaveStringsToUTF8File(AnswersFile, Answers, False) then
      Text := 'The answers could not be passed on to the program.'
    else if not Exec(ExpandConstant('{app}\wrr.exe'), 'setup "' + AnswersFile + '" "' + ResultFile + '"', '', SW_HIDE,
                     ewWaitUntilTerminated, Code) then
      Text := 'The program could not be started: ' + SysErrorMessage(Code)
    else
    begin
      if LoadStringsFromFile(ResultFile, Lines) then
        for I := 0 to GetArrayLength(Lines) - 1 do
          Text := Text + Lines[I] + #13#10;
      SetUpDone := Code = 0;
      if not SetUpDone and (Text = '') then
        Text := 'The program stopped with code ' + IntToStr(Code) + ' before it could say why. Run the installer again.';
    end;
  finally
    if not DeleteFile(AnswersFile) and FileExists(AnswersFile) then
      SaveStringToFile(AnswersFile, '', False);
  end;
  if SetUpDone then
  begin
    ResultPage.RichEditViewer.Lines.Text := Text;
    Log('The program says: ' + Text);
  end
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
    IsAside := False;
    DelTree(ExpandConstant('{app}\old'), True, True, True);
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
  if IsAside then
  begin
    if MoveProgram(ExpandConstant('{app}\old'), ExpandConstant('{app}')) then
      DelTree(ExpandConstant('{app}\old'), True, True, True)
    else if ExpandConstant('{param:RELAUNCH|0}') = '1' then    { the user is waiting for the program to come back }
      MsgBox('The update of {#AppName} broke off and the last version could not be put back. Download the installer from ' +
             '{#AppUrl}/releases and run it. Your settings and history are still there.', mbError, MB_OK);
  end;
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
