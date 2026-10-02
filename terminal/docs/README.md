# Manuals, Screenshots, and Validation Records

## Current User Manuals

- [Traditional Chinese Word manual](ECM_For_Raspberry_Pi_User_Manual_ZH-TW.docx)
- [English Word manual](ECM_For_Raspberry_Pi_User_Manual_EN.docx)

These are the rc3 manuals subsequently revised by the user. They are included in Git as provided, without reformatting, retranslating, or changing the Word documents.
The `images/` directory contains 16 non-empty original PNG screenshots for future documentation updates.

## Text Instructions Installed with the Package

- `QUICK_START_en.txt`
- `QUICK_START_zh-TW.txt`

Both text files are required inputs for the Debian builder and must be committed with the project.
The Word manuals and screenshots are stored separately in Git and are not embedded in the existing `.deb`.

## Validation and History

- [VALIDATION_SUMMARY.md](VALIDATION_SUMMARY.md): existing test results and outstanding validation work.
- [Git preparation record](GIT_PREPARATION_2026-10-02.md): project organization and planned commit scope.
- [Release notes](../UPDATE_v0.1.1-rc3.md): functional changes.

Early drafts, the empty PNG, complete raw diagnostics, and machine backups remain in the local project archive and are excluded from this commit.
