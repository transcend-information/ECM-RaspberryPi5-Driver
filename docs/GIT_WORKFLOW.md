# VS Code Source Control and a Single-Commit Workflow

## 1. Open the Correct Git Working Directory

Open the repository root or its `ECM-Install-Package.code-workspace` file.
This directory has already been cloned from the specified GitLab repository. It includes `.git`, the original branch's complete history, and the `origin` remote. There is no need to initialize another repository.

Current branch: `Bert_feature/ecm-terminal-installer`.

Remote:

```text
git@10.16.2.48:firmware/embedded-camera-module/raspberry-pi/install-package.git
```

This is an existing GitLab project. Use Push or Publish Branch with the existing `origin`; do not use "Publish to GitHub" to create another project.

## 2. Review Source Control

1. Press `Ctrl+Shift+G` to open Source Control.
2. Confirm that the branch shown at the lower left is `Bert_feature/ecm-terminal-installer`.
3. Select files to review their diffs. The main changes are the root README, the new documentation, and the complete `terminal` directory.
4. Review the EN / ZH-TW Word manuals and screenshots in `terminal/docs/`, along with the `.deb` and SHA256 file in `terminal/releases/v0.1.1-rc3/`.

Prepared changes appear under **Staged Changes**. Review any remaining files under Changes and stage all intended files before creating the single commit.
Staging does not create a commit or upload anything to the remote.
If you edit a staged file again, it will also appear under Changes. Review the new edits and select the file's `+` button to stage them again so the commit includes the latest version.

Word documents, images, and `.deb` files are binary data. VS Code's standard text diff cannot fully display their contents. Review Word documents in Word and verify artifacts using SHA256.

## 3. Create One Commit

Suggested subject and body for the single commit:

```text
feat(terminal): add ECM Terminal installer and rc3 release files

- Add prebuilt drivers, DTBOs, the libcamera stack, and deployment tools
- Integrate camera installation, switching, preview, capture, checks, and diagnostics export
- Include the Debian 0.1.1~rc3-1 artifact, SHA256, bilingual Word manuals, and screenshots
- Add English project, build, release, and Git workflow documentation
- Preserve the existing camera-installer directories and history
```

Confirm that every intended file is under Staged Changes, then select **Commit**. This creates a local commit.
If Git reports that the author name or email is not configured, enter your own company Git identity. Do not use someone else's identity.

Submitting the engineering code, required QUICK_START files, release artifacts, and manuals in one commit avoids an intermediate revision with missing build inputs.

## 4. Push the New Branch Manually

After creating the local commit, select **Publish Branch** in Source Control, or use Push with the existing `origin`.
The first push creates a branch with the same name on GitLab.

You can also run the following command from the repository root:

```bash
git push -u origin Bert_feature/ecm-terminal-installer
```

This pushes the new branch only. It does not merge the changes into `main`, `develop`, or the original Bert release branch.
Merge request creation and merge timing will be decided separately.

## 5. File Storage

- Word documents, screenshots, and `.deb` files are stored in ordinary Git for this version. Git LFS has not been configured.
- Word manuals are stored in `terminal/docs/`; valid original screenshots are stored in `terminal/docs/images/`.
- The `.deb` and checksum file are stored in the version directory `terminal/releases/v0.1.1-rc3/`.
- For future versions, create a new release subdirectory and filenames rather than overwriting the rc3 artifacts.
- If many more versions of Word documents, images, or binaries are added, Git LFS or the GitLab Package Registry can be evaluated later.
- The internal Git repository and the partner delivery package serve different purposes. Partner deliveries primarily contain release artifacts and manuals.

## References

- [VS Code Source Control](https://code.visualstudio.com/docs/sourcecontrol/overview)
- [Staging and committing](https://code.visualstudio.com/docs/sourcecontrol/staging-commits)
- [Publishing branches](https://code.visualstudio.com/docs/sourcecontrol/branches-worktrees)
- [GitLab LFS](https://docs.gitlab.com/topics/git/lfs/)
