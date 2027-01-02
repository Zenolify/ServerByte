# Desktop configuration backups

Save your settings in ServerByte Setup first. Open **Configuration backups** in ServerByte's desktop window after the local monitor starts. Choose **Export monitor settings** to save a new JSON transfer file, then use **Import monitor settings** on the destination desktop. Keep a portable export private if the service names or check details identify your systems.

An export includes the supported service check and peer settings, sampling intervals, history retention, and drive health, process stats and CPU temperature options. Local-only settings such as custom HTTP paths, launch URLs, credentials, access and alert settings, recovery permissions, and data files stay on the source. The export is a versioned ServerByte transfer file.

Import replaces the destination's monitor settings, service list and peer list after confirmation. Omitted monitor options return to their defaults. Matching checks keep their destination-only options. New or changed checks start in observe mode. New or changed Immich, Jellyfin, Nextcloud, Syncthing and Caddy checks use TCP until you configure the integration locally. New peer ports must be 1024 or higher and cannot be the dashboard port. A shorter retention period can expire monitor history. Destination login and alert settings stay in place. ServerByte saves a private copy of the current configuration before applying any import. Exit and reopen ServerByte to load the new settings.

## Save daily copies

Choose **Enable daily backups** and confirm. The preference starts off and stays local to this installation. While the desktop monitor is running, ServerByte checks once a minute and keeps one copy for each day it runs, using UTC dates. It retains the seven newest successful daily copies. It keeps up to seven additional copies from before imports or desktop restores. Disabling the schedule preserves the existing copies.

The files sit under `desktop-configuration` inside the private data folder, normally `.data` in a portable install. A custom `SERVERBYTE_DATA_DIR` or installed-app data folder takes precedence. Daily backups are named `daily-YYYY-MM-DD-….json`. Copies made before imports are named `before-import-YYYY-MM-DD-….json`. They contain the complete saved configuration and can contain sensitive settings. Keep the parent directory private and outside shared or publicly served locations. Windows checks that the snapshot folder grants access only to the current user and passes that restriction to new files. ServerByte refuses an existing folder with broader permissions and never changes its permissions. Monitor history, browser accounts and environment credentials live in separate files or settings.

## Restore a copy

With the desktop running, choose **Restore monitor settings from a daily backup**, pick the date and review the change. This uses the same monitor-settings import rules and keeps a safety copy before saving.

For a full local rollback, exit ServerByte and confirm it has stopped. Copy your current `home.json` or custom `SERVERBYTE_CONFIG` file to a private location first. Select a trusted daily or before-import copy from the same installation, then copy it over the active configuration file. A full rollback restores the saved access, integration and recovery settings. Review those settings before reopening ServerByte.
