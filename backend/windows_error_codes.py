"""What Windows' error codes mean: Windows Update (WU_E_*), component servicing (CBS_E_*), common
Windows/COM and network codes seen during updates, and installer exit codes.

Two tables:
- CODES and EXIT_CODES here: the codes seen during updates and installations, with one-line meanings in our
  own words. Served to the UI as a whole by GET /api/v1/reference/error-codes.
- data/windows-error-codes.tsv: about 7,900 more codes from the Windows SDK headers with Microsoft's own
  descriptions (source and licence in its first lines). Read at the first lookup of a code that is not in
  CODES; the UI asks for such codes one by one (GET /api/v1/reference/error-codes/lookup).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

DATA_FILE = Path(__file__).parent / "data" / "windows-error-codes.tsv"

# code -> (symbol, meaning). Keys are the HRESULT as an unsigned 32-bit number.
CODES: dict[int, tuple[str, str]] = {
    # Windows Update: success codes
    0x00240001: ("WU_S_SERVICE_STOP", "The Windows Update service stopped as requested."),
    0x00240002: ("WU_S_SELFUPDATE", "The Windows Update client updated itself."),
    0x00240003: ("WU_S_UPDATE_ERROR", "Finished, but some updates could not be applied."),
    0x00240004: ("WU_S_MARKED_FOR_DISCONNECT", "A callback will be disconnected once it returns."),
    0x00240005: ("WU_S_REBOOT_REQUIRED", "Installed; a restart finishes the installation."),
    0x00240006: ("WU_S_ALREADY_INSTALLED", "The update was already installed."),
    0x00240007: ("WU_S_ALREADY_UNINSTALLED", "The update to remove is not installed."),
    0x00240008: ("WU_S_ALREADY_DOWNLOADED", "The update was already downloaded."),
    # Windows Update: general
    0x80240001: ("WU_E_NO_SERVICE", "The Windows Update client could not provide the service."),
    0x80240002: ("WU_E_MAX_CAPACITY_REACHED", "The service reached its maximum capacity."),
    0x80240003: ("WU_E_UNKNOWN_ID", "An ID was not found."),
    0x80240004: ("WU_E_NOT_INITIALIZED", "An object could not be initialized."),
    0x80240005: ("WU_E_RANGEOVERLAP", "A requested byte range overlaps an earlier one."),
    0x80240006: ("WU_E_TOOMANYRANGES", "Too many byte ranges were requested."),
    0x80240007: ("WU_E_INVALIDINDEX", "A collection index was out of range."),
    0x80240008: ("WU_E_ITEMNOTFOUND", "The requested item was not found."),
    0x80240009: ("WU_E_OPERATIONINPROGRESS", "Another Windows Update operation was running at the same time."),
    0x8024000A: ("WU_E_COULDNOTCANCEL", "The operation could not be cancelled."),
    0x8024000B: ("WU_E_CALL_CANCELLED", "The operation was cancelled."),
    0x8024000C: ("WU_E_NOOP", "Nothing had to be done."),
    0x8024000D: ("WU_E_XML_MISSINGDATA", "The update's XML data lacks required information."),
    0x8024000E: ("WU_E_XML_INVALID", "The update's XML data contains invalid information."),
    0x8024000F: ("WU_E_CYCLE_DETECTED", "The update metadata refers to itself in a loop."),
    0x80240010: ("WU_E_TOO_DEEP_RELATION", "Update relationships are nested too deeply to evaluate."),
    0x80240011: ("WU_E_INVALID_RELATIONSHIP", "An update relationship is invalid."),
    0x80240012: ("WU_E_REG_VALUE_INVALID", "A registry value was invalid."),
    0x80240013: ("WU_E_DUPLICATE_ITEM", "An item was added to a list twice."),
    0x80240016: ("WU_E_INSTALL_NOT_ALLOWED", "Another installation was running, or a required restart was pending."),
    0x80240017: ("WU_E_NOT_APPLICABLE", "No update applies to this computer."),
    0x80240018: ("WU_E_NO_USERTOKEN", "A required user token was missing."),
    0x80240019: ("WU_E_EXCLUSIVE_INSTALL_CONFLICT", "This update must be installed on its own, not with others."),
    0x8024001A: ("WU_E_POLICY_NOT_SET", "A policy value is not set."),
    0x8024001B: ("WU_E_SELFUPDATE_IN_PROGRESS", "The Windows Update client was updating itself."),
    0x8024001D: ("WU_E_INVALID_UPDATE", "The update's metadata is invalid."),
    0x8024001E: ("WU_E_SERVICE_STOP", "The service or Windows was shutting down."),
    0x8024001F: ("WU_E_NO_CONNECTION", "No network connection was available."),
    0x80240020: ("WU_E_NO_INTERACTIVE_USER", "The operation needs a logged-on user."),
    0x80240021: ("WU_E_TIME_OUT", "The operation timed out."),
    0x80240022: ("WU_E_ALL_UPDATES_FAILED", "Every update in the operation failed."),
    0x80240023: ("WU_E_EULAS_DECLINED", "The license terms of all updates were declined."),
    0x80240024: ("WU_E_NO_UPDATE", "There were no updates."),
    0x80240025: ("WU_E_USER_ACCESS_DISABLED", "Group Policy blocks access to Windows Update."),
    0x80240026: ("WU_E_INVALID_UPDATE_TYPE", "The update type is invalid."),
    0x80240027: ("WU_E_URL_TOO_LONG", "A URL is too long."),
    0x80240028: ("WU_E_UNINSTALL_NOT_ALLOWED", "Removal is only allowed when WSUS requests it."),
    0x80240029: ("WU_E_INVALID_PRODUCT_LICENSE", "An unlicensed application may have hidden some updates from the search."),
    0x8024002A: ("WU_E_MISSING_HANDLER", "A component needed to detect updates is missing."),
    0x8024002B: ("WU_E_LEGACYSERVER", "The operation needs a newer update server."),
    0x8024002C: ("WU_E_BIN_SOURCE_ABSENT", "A delta update needs its source files, which are missing."),
    0x8024002D: ("WU_E_SOURCE_ABSENT", "A full-file update needs its source files, which are missing."),
    0x8024002E: ("WU_E_WU_DISABLED", "Access to an unmanaged update server is not allowed."),
    0x8024002F: ("WU_E_CALL_CANCELLED_BY_POLICY", "The policy \"Turn off access to all Windows Update features\" stopped it."),
    0x80240030: ("WU_E_INVALID_PROXY_SERVER", "The proxy list has an invalid format."),
    0x80240031: ("WU_E_INVALID_FILE", "A file has the wrong format."),
    0x80240032: ("WU_E_INVALID_CRITERIA", "The search criteria are invalid."),
    0x80240033: ("WU_E_EULA_UNAVAILABLE", "The license terms could not be downloaded."),
    0x80240034: ("WU_E_DOWNLOAD_FAILED", "The download failed."),
    0x80240035: ("WU_E_UPDATE_NOT_PROCESSED", "The update was not processed."),
    0x80240036: ("WU_E_INVALID_OPERATION", "The operation is not possible in the current state."),
    0x80240037: ("WU_E_NOT_SUPPORTED", "The operation is not supported."),
    0x80240038: ("WU_E_WINHTTP_INVALID_FILE", "The server sent a file of an unexpected type."),
    0x80240039: ("WU_E_TOO_MANY_RESYNC", "The server asked for a resync too many times."),
    0x80240040: ("WU_E_NO_SERVER_CORE_SUPPORT", "This method does not run on Server Core."),
    0x80240041: ("WU_E_SYSPREP_IN_PROGRESS", "Not available while Sysprep runs."),
    0x80240042: ("WU_E_UNKNOWN_SERVICE", "This update service is not registered any more."),
    0x80240043: ("WU_E_NO_UI_SUPPORT", "The Windows Update user interface is not supported."),
    0x8024043D: ("WU_E_SERVICEPROP_NOTAVAIL", "A requested service property is not available."),
    0x80240FFF: ("WU_E_UNEXPECTED", "An unexpected Windows Update error."),
    # Windows Installer (MSI) updates
    0x80241001: ("WU_E_MSI_WRONG_VERSION", "Windows Installer is too old; the search may have missed updates."),
    0x80241002: ("WU_E_MSI_NOT_CONFIGURED", "Windows Installer is not configured; the search may have missed updates."),
    0x80241003: ("WU_E_MSP_DISABLED", "A policy turns off Windows Installer patching; the search may have missed updates."),
    0x80241004: ("WU_E_MSI_WRONG_APP_CONTEXT", "A per-user installation of the application cannot take this update."),
    0x80241FFF: ("WU_E_MSP_UNEXPECTED", "Windows Installer failed; the search may have missed updates."),
    # Update handler (the installer behind each update)
    0x80242000: ("WU_E_UH_REMOTEUNAVAILABLE", "No remote process was available for the update handler."),
    0x80242001: ("WU_E_UH_LOCALONLY", "The update handler can only run locally."),
    0x80242002: ("WU_E_UH_UNKNOWNHANDLER", "The update handler was not recognized."),
    0x80242003: ("WU_E_UH_REMOTEALREADYACTIVE", "A remote update handler already exists."),
    0x80242004: ("WU_E_UH_DOESNOTSUPPORTACTION", "The update does not support this action (install or remove)."),
    0x80242005: ("WU_E_UH_WRONGHANDLER", "The wrong update handler was used."),
    0x80242006: ("WU_E_UH_INVALIDMETADATA", "The update contains invalid metadata."),
    0x80242007: ("WU_E_UH_INSTALLERHUNG", "The installer took longer than allowed."),
    0x80242008: ("WU_E_UH_OPERATIONCANCELLED", "The installation of this update was cancelled."),
    0x80242009: ("WU_E_UH_BADHANDLERXML", "The update handler's metadata is invalid."),
    0x8024200A: ("WU_E_UH_CANREQUIREINPUT", "The update needs user input during installation."),
    0x8024200B: ("WU_E_UH_INSTALLERFAILURE", "The installer failed on one or more updates."),
    0x8024200C: ("WU_E_UH_FALLBACKTOSELFCONTAINED", "The full package is needed instead of the delta."),
    0x8024200D: ("WU_E_UH_NEEDANOTHERDOWNLOAD", "The update has to be downloaded again."),
    0x8024200E: ("WU_E_UH_NOTIFYFAILURE", "The installer could not report its result."),
    0x8024200F: ("WU_E_UH_INCONSISTENT_FILE_NAMES", "File names in the metadata and the package do not match."),
    0x80242010: ("WU_E_UH_FALLBACKERROR", "Switching to the full package failed."),
    0x80242011: ("WU_E_UH_TOOMANYDOWNLOADREQUESTS", "Too many download requests for one update."),
    0x80242012: ("WU_E_UH_UNEXPECTEDCBSRESPONSE", "Component servicing (CBS) answered unexpectedly."),
    0x80242013: ("WU_E_UH_BADCBSPACKAGEID", "The servicing package ID in the metadata is invalid."),
    0x80242014: ("WU_E_UH_POSTREBOOTSTILLPENDING", "The work after the restart is still running."),
    0x80242015: ("WU_E_UH_POSTREBOOTRESULTUNKNOWN", "The result of the work after the restart is unknown."),
    0x80242016: ("WU_E_UH_POSTREBOOTUNEXPECTEDSTATE", "After the restart the update is in an unexpected state."),
    0x80242017: ("WU_E_UH_NEW_SERVICING_STACK_REQUIRED", "A newer servicing stack update must be installed first."),
    0x80242FFF: ("WU_E_UH_UNEXPECTED", "An unexpected update handler error."),
    # Installation results
    0x80243001: ("WU_E_INSTALLATION_RESULTS_UNKNOWN_VERSION", "Stored installation results have an unknown format."),
    0x80243002: ("WU_E_INSTALLATION_RESULTS_INVALID_DATA", "Stored installation results are invalid."),
    0x80243003: ("WU_E_INSTALLATION_RESULTS_NOT_FOUND", "No installation results; the operation may not have started."),
    0x80243004: ("WU_E_TRAYICON_FAILURE", "The notification icon could not be created."),
    0x80243FFD: ("WU_E_NON_UI_MODE", "No user interface in this mode."),
    0x80243FFE: ("WU_E_WUCLTUI_UNSUPPORTED_VERSION", "The Windows Update UI version is not supported."),
    0x80243FFF: ("WU_E_AUCLIENT_UNEXPECTED", "An unexpected Windows Update UI error."),
    # Protocol talker (communication with the update server)
    0x80244000: ("WU_E_PT_SOAPCLIENT_BASE", "A SOAP client error talking to the update server."),
    0x80244001: ("WU_E_PT_SOAPCLIENT_INITIALIZE", "The SOAP client could not start (MSXML problem?)."),
    0x80244002: ("WU_E_PT_SOAPCLIENT_OUTOFMEMORY", "The SOAP client ran out of memory."),
    0x80244003: ("WU_E_PT_SOAPCLIENT_GENERATE", "The request to the update server could not be built."),
    0x80244004: ("WU_E_PT_SOAPCLIENT_CONNECT", "No connection to the update server."),
    0x80244005: ("WU_E_PT_SOAPCLIENT_SEND", "The request to the update server could not be sent."),
    0x80244006: ("WU_E_PT_SOAPCLIENT_SERVER", "The update server returned an error."),
    0x80244007: ("WU_E_PT_SOAPCLIENT_SOAPFAULT", "The update server answered with a SOAP fault."),
    0x80244008: ("WU_E_PT_SOAPCLIENT_PARSEFAULT", "A SOAP fault from the update server could not be read."),
    0x80244009: ("WU_E_PT_SOAPCLIENT_READ", "Reading the update server's answer failed."),
    0x8024400A: ("WU_E_PT_SOAPCLIENT_PARSE", "The update server's answer could not be parsed."),
    0x8024400B: ("WU_E_PT_SOAP_VERSION", "The update server's SOAP envelope is not recognized."),
    0x8024400C: ("WU_E_PT_SOAP_MUST_UNDERSTAND", "A required SOAP header was not understood."),
    0x8024400D: ("WU_E_PT_SOAP_CLIENT", "The update server rejected the request as malformed."),
    0x8024400E: ("WU_E_PT_SOAP_SERVER", "The update server could not process the request; try again later."),
    0x8024400F: ("WU_E_PT_WMI_ERROR", "A WMI error occurred."),
    0x80244010: ("WU_E_PT_EXCEEDED_MAX_SERVER_TRIPS", "Too many round trips to the update server."),
    0x80244011: ("WU_E_PT_SUS_SERVER_NOT_SET", "The WSUS server policy value is missing."),
    0x80244012: ("WU_E_PT_DOUBLE_INITIALIZATION", "An object was initialized twice."),
    0x80244013: ("WU_E_PT_INVALID_COMPUTER_NAME", "The computer name could not be determined."),
    0x80244015: ("WU_E_PT_REFRESH_CACHE_REQUIRED", "The update server changed; the client must refresh its state."),
    0x80244016: ("WU_E_PT_HTTP_STATUS_BAD_REQUEST", "The update server answered HTTP 400 (bad request)."),
    0x80244017: ("WU_E_PT_HTTP_STATUS_DENIED", "The update server answered HTTP 401 (authentication required)."),
    0x80244018: ("WU_E_PT_HTTP_STATUS_FORBIDDEN", "The update server answered HTTP 403 (forbidden), often a proxy or firewall."),
    0x80244019: ("WU_E_PT_HTTP_STATUS_NOT_FOUND", "The update server answered HTTP 404 (not found)."),
    0x8024401A: ("WU_E_PT_HTTP_STATUS_BAD_METHOD", "The update server answered HTTP 405 (method not allowed)."),
    0x8024401B: ("WU_E_PT_HTTP_STATUS_PROXY_AUTH_REQ", "The proxy answered HTTP 407 (proxy authentication required)."),
    0x8024401C: ("WU_E_PT_HTTP_STATUS_REQUEST_TIMEOUT", "The update server answered HTTP 408 (request timeout)."),
    0x8024401D: ("WU_E_PT_HTTP_STATUS_CONFLICT", "The update server answered HTTP 409 (conflict)."),
    0x8024401E: ("WU_E_PT_HTTP_STATUS_GONE", "The update server answered HTTP 410 (gone)."),
    0x8024401F: ("WU_E_PT_HTTP_STATUS_SERVER_ERROR", "The update server answered HTTP 500 (internal error)."),
    0x80244020: ("WU_E_PT_HTTP_STATUS_NOT_SUPPORTED", "The update server answered HTTP 501 (not implemented)."),
    0x80244021: ("WU_E_PT_HTTP_STATUS_BAD_GATEWAY", "A proxy or gateway answered HTTP 502 (bad gateway)."),
    0x80244022: ("WU_E_PT_HTTP_STATUS_SERVICE_UNAVAIL", "The update server answered HTTP 503 (overloaded or down)."),
    0x80244023: ("WU_E_PT_HTTP_STATUS_GATEWAY_TIMEOUT", "A proxy or gateway answered HTTP 504 (gateway timeout)."),
    0x80244024: ("WU_E_PT_HTTP_STATUS_VERSION_NOT_SUP", "The update server answered HTTP 505 (HTTP version not supported)."),
    0x80244025: ("WU_E_PT_FILE_LOCATIONS_CHANGED", "File locations changed; the client must refresh and retry."),
    0x80244026: ("WU_E_PT_REGISTRATION_NOT_SUPPORTED", "Only WSUS servers accept this registration."),
    0x80244027: ("WU_E_PT_NO_AUTH_PLUGINS_REQUESTED", "The update server sent an empty authentication list."),
    0x80244028: ("WU_E_PT_NO_AUTH_COOKIES_CREATED", "No valid authentication cookie could be created."),
    0x80244029: ("WU_E_PT_INVALID_CONFIG_PROP", "A configuration value is wrong."),
    0x8024402A: ("WU_E_PT_CONFIG_PROP_MISSING", "A configuration value is missing."),
    0x8024402B: ("WU_E_PT_HTTP_STATUS_NOT_MAPPED", "An HTTP error without a more specific code."),
    0x8024402C: ("WU_E_PT_WINHTTP_NAME_NOT_RESOLVED", "The proxy or update server name could not be resolved (DNS)."),
    0x8024402F: ("WU_E_PT_ECP_SUCCEEDED_WITH_ERRORS", "Processing the external cab file had some errors."),
    0x80244030: ("WU_E_PT_ECP_INIT_FAILED", "The external cab processor could not start."),
    0x80244031: ("WU_E_PT_ECP_INVALID_FILE_FORMAT", "A metadata file has an invalid format."),
    0x80244032: ("WU_E_PT_ECP_INVALID_METADATA", "The external cab file has invalid metadata."),
    0x80244033: ("WU_E_PT_ECP_FAILURE_TO_EXTRACT_DIGEST", "The file hash could not be read from a cab file."),
    0x80244034: ("WU_E_PT_ECP_FAILURE_TO_DECOMPRESS_CAB_FILE", "A cab file could not be unpacked."),
    0x80244035: ("WU_E_PT_ECP_FILE_LOCATION_ERROR", "File locations could not be read."),
    0x80244FFF: ("WU_E_PT_UNEXPECTED", "An unexpected error talking to the update server."),
    # Redirector
    0x80245001: ("WU_E_REDIRECTOR_LOAD_XML", "The redirector file could not be loaded."),
    0x80245002: ("WU_E_REDIRECTOR_S_FALSE", "The redirector file lacks required information."),
    0x80245003: ("WU_E_REDIRECTOR_ID_SMALLER", "The downloaded redirector file is older than the cached one."),
    0x8024502D: ("WU_E_PT_SAME_REDIR_ID", "No newer redirector file could be downloaded."),
    0x8024502E: ("WU_E_PT_NO_MANAGED_RECOVER", "Redirector recovery is not possible on a managed client."),
    0x80245FFF: ("WU_E_REDIRECTOR_UNEXPECTED", "An unexpected redirector error."),
    # Download manager
    0x80246001: ("WU_E_DM_URLNOTAVAILABLE", "The file to download has no URL."),
    0x80246002: ("WU_E_DM_INCORRECTFILEHASH", "The downloaded file's hash does not match (damaged or changed in transit)."),
    0x80246003: ("WU_E_DM_UNKNOWNALGORITHM", "The file uses an unknown hash algorithm."),
    0x80246004: ("WU_E_DM_NEEDDOWNLOADREQUEST", "A download request is needed first."),
    0x80246005: ("WU_E_DM_NONETWORK", "No network connection for the download."),
    0x80246006: ("WU_E_DM_WRONGBITSVERSION", "The BITS version is not supported."),
    0x80246007: ("WU_E_DM_NOTDOWNLOADED", "The update has not been downloaded."),
    0x80246008: ("WU_E_DM_FAILTOCONNECTTOBITS", "The download service BITS did not respond."),
    0x80246009: ("WU_E_DM_BITSTRANSFERERROR", "A BITS transfer error."),
    0x8024600A: ("WU_E_DM_DOWNLOADLOCATIONCHANGED", "The download source moved; the download starts again."),
    0x8024600B: ("WU_E_DM_CONTENTCHANGED", "The update content changed; the download starts again."),
    0x80246FFF: ("WU_E_DM_UNEXPECTED", "An unexpected download error."),
    # Offline scan
    0x80247001: ("WU_E_OL_INVALID_SCANFILE", "The offline scan package is invalid."),
    0x80247002: ("WU_E_OL_NEWCLIENT_REQUIRED", "The offline scan package needs a newer Windows Update client."),
    0x80247FFF: ("WU_E_OL_UNEXPECTED", "The search with the offline scan package failed."),
    # Data store
    0x80248000: ("WU_E_DS_SHUTDOWN", "The Windows Update client was shutting down."),
    0x80248001: ("WU_E_DS_INUSE", "The Windows Update database was in use."),
    0x80248002: ("WU_E_DS_INVALID", "The Windows Update database is in an unexpected state."),
    0x80248003: ("WU_E_DS_TABLEMISSING", "The Windows Update database is missing a table."),
    0x80248004: ("WU_E_DS_TABLEINCORRECT", "A Windows Update database table has unexpected columns."),
    0x80248005: ("WU_E_DS_INVALIDTABLENAME", "A Windows Update database table does not exist."),
    0x80248006: ("WU_E_DS_BADVERSION", "The Windows Update database has an unexpected version."),
    0x80248007: ("WU_E_DS_NODATA", "The requested information is not in the Windows Update database."),
    0x80248008: ("WU_E_DS_MISSINGDATA", "The Windows Update database lacks required data."),
    0x80248009: ("WU_E_DS_MISSINGREF", "The Windows Update database refers to missing data."),
    0x8024800A: ("WU_E_DS_UNKNOWNHANDLER", "The update's handler is not known."),
    0x8024800B: ("WU_E_DS_CANTDELETE", "The update is still used by a service and was not deleted."),
    0x8024800C: ("WU_E_DS_LOCKTIMEOUTEXPIRED", "The Windows Update database could not be locked in time."),
    0x8024800D: ("WU_E_DS_NOCATEGORIES", "A category without a parent could not be added."),
    0x8024800E: ("WU_E_DS_ROWEXISTS", "A database row with the same key exists."),
    0x8024800F: ("WU_E_DS_STOREFILELOCKED", "Another process locks the Windows Update database."),
    0x80248010: ("WU_E_DS_CANNOTREGISTER", "The database cannot be registered with COM in this process."),
    0x80248011: ("WU_E_DS_UNABLETOSTART", "The database could not be opened in another process."),
    0x80248013: ("WU_E_DS_DUPLICATEUPDATEID", "The server listed one update twice, with different revisions."),
    0x80248014: ("WU_E_DS_UNKNOWNSERVICE", "The update service is not in the database."),
    0x80248015: ("WU_E_DS_SERVICEEXPIRED", "The update service registration expired."),
    0x80248016: ("WU_E_DS_DECLINENOTALLOWED", "This update cannot be hidden (mandatory or deployed by WSUS)."),
    0x80248017: ("WU_E_DS_TABLESESSIONMISMATCH", "A table does not belong to this session."),
    0x80248018: ("WU_E_DS_SESSIONLOCKMISMATCH", "A lock does not belong to this session."),
    0x80248019: ("WU_E_DS_NEEDWINDOWSSERVICE", "The Windows Update service registration cannot be removed."),
    0x8024801A: ("WU_E_DS_INVALIDOPERATION", "The database operation is not allowed."),
    0x8024801B: ("WU_E_DS_SCHEMAMISMATCH", "A backup table does not match the database schema."),
    0x8024801C: ("WU_E_DS_RESETREQUIRED", "The database session must be reset."),
    0x8024801D: ("WU_E_DS_IMPERSONATED", "The database refuses impersonated requests."),
    0x80248FFF: ("WU_E_DS_UNEXPECTED", "An unexpected Windows Update database error."),
    # Inventory
    0x80249001: ("WU_E_INVENTORY_PARSEFAILED", "An inventory rule file could not be parsed."),
    0x80249002: ("WU_E_INVENTORY_GET_INVENTORY_TYPE_FAILED", "The inventory type could not be read from the server."),
    0x80249003: ("WU_E_INVENTORY_RESULT_UPLOAD_FAILED", "The inventory result could not be uploaded."),
    0x80249004: ("WU_E_INVENTORY_UNEXPECTED", "An unexpected inventory error."),
    0x80249005: ("WU_E_INVENTORY_WMI_ERROR", "A WMI error during inventory."),
    # Automatic Updates
    0x8024A000: ("WU_E_AU_NOSERVICE", "Automatic Updates could not handle the request."),
    0x8024A002: ("WU_E_AU_NONLEGACYSERVER", "The old Automatic Updates client stopped: the WSUS server was upgraded."),
    0x8024A003: ("WU_E_AU_LEGACYCLIENTDISABLED", "The old Automatic Updates client is disabled."),
    0x8024A004: ("WU_E_AU_PAUSED", "Automatic Updates is paused."),
    0x8024A005: ("WU_E_AU_NO_REGISTERED_SERVICE", "No unmanaged update service is registered."),
    0x8024AFFF: ("WU_E_AU_UNEXPECTED", "An unexpected Automatic Updates error."),
    # Drivers
    0x8024C001: ("WU_E_DRV_PRUNED", "A driver was skipped."),
    0x8024C002: ("WU_E_DRV_NOPROP_OR_LEGACY", "A driver property is missing; the driver may not meet the requirements."),
    0x8024C003: ("WU_E_DRV_REG_MISMATCH", "A driver registry value has the wrong type."),
    0x8024C004: ("WU_E_DRV_NO_METADATA", "The driver update lacks metadata."),
    0x8024C005: ("WU_E_DRV_MISSING_ATTRIBUTE", "The driver update lacks a required attribute."),
    0x8024C006: ("WU_E_DRV_SYNC_FAILED", "Driver synchronization failed."),
    0x8024C007: ("WU_E_DRV_NO_PRINTER_CONTENT", "Printer information for the synchronization is missing."),
    0x8024CFFF: ("WU_E_DRV_UNEXPECTED", "An unexpected driver error."),
    # Windows Update client setup
    0x8024D001: ("WU_E_SETUP_INVALID_INFDATA", "Updating the Windows Update client failed: invalid INF data."),
    0x8024D002: ("WU_E_SETUP_INVALID_IDENTDATA", "Updating the Windows Update client failed: invalid wuident.cab."),
    0x8024D003: ("WU_E_SETUP_ALREADY_INITIALIZED", "Updating the Windows Update client failed: setup was initialized twice."),
    0x8024D004: ("WU_E_SETUP_NOT_INITIALIZED", "Updating the Windows Update client failed: setup did not initialize."),
    0x8024D005: ("WU_E_SETUP_SOURCE_VERSION_MISMATCH", "Updating the Windows Update client failed: file versions do not match the INF."),
    0x8024D006: ("WU_E_SETUP_TARGET_VERSION_GREATER", "Updating the Windows Update client failed: an installed file is newer."),
    0x8024D007: ("WU_E_SETUP_REGISTRATION_FAILED", "Updating the Windows Update client failed: regsvr32 reported an error."),
    0x8024D009: ("WU_E_SETUP_SKIP_UPDATE", "The Windows Update client update was skipped (wuident.cab)."),
    0x8024D00A: ("WU_E_SETUP_UNSUPPORTED_CONFIGURATION", "Updating the Windows Update client failed: configuration not supported."),
    0x8024D00B: ("WU_E_SETUP_BLOCKED_CONFIGURATION", "Updating the Windows Update client is blocked on this computer."),
    0x8024D00C: ("WU_E_SETUP_REBOOT_TO_FIX", "Updating the Windows Update client needs a restart first."),
    0x8024D00D: ("WU_E_SETUP_ALREADYRUNNING", "The Windows Update client setup is already running."),
    0x8024D00E: ("WU_E_SETUP_REBOOTREQUIRED", "The Windows Update client setup needs a restart to finish."),
    0x8024D00F: ("WU_E_SETUP_HANDLER_EXEC_FAILURE", "Updating the Windows Update client failed: the setup handler failed."),
    0x8024D010: ("WU_E_SETUP_INVALID_REGISTRY_DATA", "Updating the Windows Update client failed: invalid registry data."),
    0x8024D013: ("WU_E_SETUP_WRONG_SERVER_VERSION", "Updating the Windows Update client failed: the server lacks the client version."),
    0x8024DFFF: ("WU_E_SETUP_UNEXPECTED", "Updating the Windows Update client failed unexpectedly."),
    # Expression evaluator (applicability rules)
    0x8024E001: ("WU_E_EE_UNKNOWN_EXPRESSION", "An applicability rule is not recognized."),
    0x8024E002: ("WU_E_EE_INVALID_EXPRESSION", "An applicability rule is invalid."),
    0x8024E003: ("WU_E_EE_MISSING_METADATA", "An applicability rule has wrong or missing metadata."),
    0x8024E004: ("WU_E_EE_INVALID_VERSION", "An applicability rule has an unsupported version."),
    0x8024E005: ("WU_E_EE_NOT_INITIALIZED", "The rule evaluator could not start."),
    0x8024E006: ("WU_E_EE_INVALID_ATTRIBUTEDATA", "An applicability rule has an invalid attribute."),
    0x8024E007: ("WU_E_EE_CLUSTER_ERROR", "The cluster state could not be read."),
    0x8024EFFF: ("WU_E_EE_UNEXPECTED", "An unexpected rule evaluator error."),
    # Reporter
    0x8024F001: ("WU_E_REPORTER_EVENTCACHECORRUPT", "The event cache file is damaged."),
    0x8024F002: ("WU_E_REPORTER_EVENTNAMESPACEPARSEFAILED", "The event namespace description could not be parsed."),
    0x8024F003: ("WU_E_INVALID_EVENT", "An event is invalid."),
    0x8024F004: ("WU_E_SERVER_BUSY", "The server was too busy to accept the event."),
    0x8024FFFF: ("WU_E_REPORTER_UNEXPECTED", "An unexpected reporting error."),
    # Component servicing (CBS, DISM)
    0x800F0805: ("CBS_E_INVALID_PACKAGE", "The servicing package is not valid."),
    0x800F0806: ("CBS_E_PENDING", "Another servicing operation waits for a restart."),
    0x800F080C: ("CBS_E_UNKNOWN_UPDATE", "The feature or package name is not known."),
    0x800F0816: ("CBS_E_DPX_JOB_STATE_SAVED", "Unpacking the package was interrupted; it continues later."),
    0x800F081E: ("CBS_E_NOT_APPLICABLE", "The package does not apply to this computer."),
    0x800F081F: ("CBS_E_SOURCE_MISSING", "The source files for the feature or repair were not found."),
    0x800F0820: ("CBS_E_CANCEL", "The servicing operation was cancelled."),
    0x800F0821: ("CBS_E_ABORT", "The servicing operation was cancelled or timed out."),
    0x800F0823: ("CBS_E_NEW_SERVICING_STACK_REQUIRED", "A newer servicing stack update must be installed first."),
    0x800F0825: ("CBS_E_CANNOT_UNINSTALL", "This package cannot be removed."),
    0x800F0831: ("CBS_E_STORE_CORRUPTION", "The component store is damaged or misses a previous update."),
    0x800F0900: ("CBS_E_XML_PARSER_FAILURE", "A servicing manifest could not be read."),
    0x800F0920: ("CBS_E_HANG_DETECTED", "Servicing stopped responding."),
    0x800F0922: ("CBS_E_INSTALLERS_FAILED", "A setup step failed during servicing (often a full System Reserved partition or no connection to the update service)."),
    0x800F0988: ("PSFX_E_INVALID_DELTA_COMBINATION", "The update's delta files do not fit the installed files."),
    # Windows (Win32 errors as HRESULT) seen during updates
    0x80004004: ("E_ABORT", "The operation was aborted."),
    0x80004005: ("E_FAIL", "An unspecified failure."),
    0x80070002: ("ERROR_FILE_NOT_FOUND", "A file was not found."),
    0x80070003: ("ERROR_PATH_NOT_FOUND", "A path was not found."),
    0x80070005: ("E_ACCESSDENIED", "Access denied."),
    0x8007000D: ("ERROR_INVALID_DATA", "The data is invalid."),
    0x8007000E: ("E_OUTOFMEMORY", "Out of memory."),
    0x80070020: ("ERROR_SHARING_VIOLATION", "A file is in use by another process."),
    0x80070057: ("E_INVALIDARG", "An argument is invalid."),
    0x80070070: ("ERROR_DISK_FULL", "The disk is full."),
    0x80070422: ("ERROR_SERVICE_DISABLED", "A required service is disabled (often Windows Update or BITS)."),
    0x8007041D: ("ERROR_SERVICE_REQUEST_TIMEOUT", "A service did not answer in time."),
    0x8007045B: ("ERROR_SHUTDOWN_IN_PROGRESS", "Windows was shutting down."),
    0x80070490: ("ERROR_NOT_FOUND", "An element was not found."),
    0x8007054F: ("ERROR_INTERNAL_ERROR", "An internal error occurred."),
    0x80070570: ("ERROR_FILE_CORRUPT", "A file or directory is damaged."),
    0x800705B4: ("ERROR_TIMEOUT", "The operation timed out."),
    0x80070643: ("ERROR_INSTALL_FAILURE", "The installation failed (Windows Installer error 1603)."),
    0x80070652: ("ERROR_INSTALL_ALREADY_RUNNING", "Another installation is running (Windows Installer error 1618)."),
    0x800706BA: ("RPC_S_SERVER_UNAVAILABLE", "The RPC server is unavailable."),
    0x800706BE: ("RPC_S_CALL_FAILED", "The remote procedure call failed."),
    0x80070BC2: ("ERROR_SUCCESS_REBOOT_REQUIRED", "Installed; a restart finishes the installation (3010)."),
    0x80070BC9: ("ERROR_FAIL_REBOOT_REQUIRED", "A pending restart must happen before this can install (3017)."),
    0x80073712: ("ERROR_SXS_COMPONENT_STORE_CORRUPT", "The component store is damaged."),
    0x8007371B: ("ERROR_SXS_TRANSACTION_CLOSURE_INCOMPLETE", "Components the update needs are missing from the component store."),
    # Network (WinHTTP / WinINet) during downloads
    0x80072EE2: ("ERROR_INTERNET_TIMEOUT", "The connection timed out."),
    0x80072EE7: ("ERROR_INTERNET_NAME_NOT_RESOLVED", "A server name could not be resolved (DNS)."),
    0x80072EFD: ("ERROR_INTERNET_CANNOT_CONNECT", "No connection to the server."),
    0x80072EFE: ("ERROR_INTERNET_CONNECTION_ABORTED", "The connection was aborted."),
    0x80072F8F: ("ERROR_WINHTTP_SECURE_FAILURE", "The TLS connection failed (certificate, time or TLS settings)."),
    0x80190194: ("BG_E_HTTP_ERROR_404", "The download server answered HTTP 404 (not found)."),
}

# Installer exit codes (decimal), as software and MSI installations report them
EXIT_CODES: dict[int, tuple[str, str]] = {
    0: ("ERROR_SUCCESS", "Finished without errors."),
    1602: ("ERROR_INSTALL_USEREXIT", "The installation was cancelled."),
    1603: ("ERROR_INSTALL_FAILURE", "A fatal error during installation; the installer's log tells which step."),
    1605: ("ERROR_UNKNOWN_PRODUCT", "The product is not installed."),
    1618: ("ERROR_INSTALL_ALREADY_RUNNING", "Another installation is running."),
    1619: ("ERROR_INSTALL_PACKAGE_OPEN_FAILED", "The installation package could not be opened."),
    1620: ("ERROR_INSTALL_PACKAGE_INVALID", "The installation package is invalid."),
    1625: ("ERROR_INSTALL_PACKAGE_REJECTED", "A policy forbids this installation."),
    1638: ("ERROR_PRODUCT_VERSION", "Another version of the product is already installed."),
    1641: ("ERROR_SUCCESS_REBOOT_INITIATED", "Installed; the installer started a restart."),
    3010: ("ERROR_SUCCESS_REBOOT_REQUIRED", "Installed; a restart finishes the installation."),
    3017: ("ERROR_FAIL_REBOOT_REQUIRED", "A pending restart must happen first."),
}


def parse_code(value) -> int | None:
    """An HRESULT from what agents and Windows report: "0x8024000B", "8024000B", the signed decimal
    -2145124341 or the int. None when it is no 32-bit number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        try:
            if text.lower().startswith("0x"):
                number = int(text, 16)
            elif text.lstrip("-").isdigit():
                number = int(text)
            elif len(text) == 8:
                number = int(text, 16)
            else:
                return None
        except ValueError:
            return None
    else:
        return None
    if -0x80000000 <= number < 0:
        number += 0x1_0000_0000
    return number if 0 <= number <= 0xFFFFFFFF else None


def hex_code(value) -> str | None:
    """The code as the UI shows it, "0x8024000B"; None for no code or 0 (0 says nothing)."""
    number = parse_code(value)
    return f"0x{number:08X}" if number else None


@lru_cache(maxsize=1)
def microsoft_codes() -> dict[int, tuple[str, str]]:
    """data/windows-error-codes.tsv: code -> (symbol, description or "")"""
    codes = {}
    with DATA_FILE.open(encoding="utf-8") as lines:
        for line in lines:
            if not line.startswith("#"):
                code, symbol, *text = line.rstrip("\n").split("\t")
                codes[int(code, 16)] = (symbol, text[0] if text else "")
    return codes


def describe(value) -> dict | None:
    """{"code", "symbol", "meaning"} for a known code, else None. Our own table first, then Microsoft's;
    0x8007xxxx is the Win32 error xxxx as an HRESULT. The meaning is "" when only the symbol is known."""
    number = parse_code(value)
    if not number:
        return None
    entry = CODES.get(number) or microsoft_codes().get(number)
    if entry is None and number >> 16 == 0x8007:
        entry = microsoft_codes().get(number & 0xFFFF)
    if entry is None:
        return None
    return {"code": f"0x{number:08X}", "symbol": entry[0], "meaning": entry[1]}


def installer_exit_codes() -> dict[int, tuple[str, str]]:
    """EXIT_CODES and the rest of Windows Installer's range. Other exit codes are left out: a script's
    exit code 1 or 5 is its own and no Win32 error."""
    known = microsoft_codes()
    return {**{c: known[c] for c in range(1601, 1655) if c in known and known[c][1]}, **EXIT_CODES}


def table() -> dict:
    """The whole reference for the UI: HRESULTs by "0x........", exit codes by their decimal number."""
    return {
        "codes": {f"0x{c:08X}": {"symbol": s, "meaning": m} for c, (s, m) in CODES.items()},
        "exitCodes": {str(c): {"symbol": s, "meaning": m} for c, (s, m) in installer_exit_codes().items()},
        "source": "Codes and symbols as documented by Microsoft (Windows Update error reference, winerror.h); meanings in our own words, further descriptions (c) Microsoft, CC BY 4.0.",
    }
