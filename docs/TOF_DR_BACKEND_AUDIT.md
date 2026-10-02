# TOF-DR Backend Interface Audit

Date: 2026-07-15  
Reference installation: `C:\TOF-DR`

## Decision

TOF-DR 3.4 contains a real COM Automation object model used by the vendor's
SmartSoft-TOF integration. The current installation cannot be treated as a
safe, supported third-party backend because the main executable's COM server
registration failed and no public SDK or Automation contract is supplied.

No registration, command-line maintenance switch, database write, or other
change to the reference installation was performed during this audit.

This document records capability evidence only. TOF-SIMS Studio does not
currently register, activate, automate, or depend on the vendor COM server;
the local Python pipeline remains the product backend.

## Installation evidence

- `C:\TOF-DR\TOF-DR Installation Instructions.pdf`, page 5, says that a
  `TOF_DR.exe` registration error prevents SmartSoft-TOF from bringing up
  TOF-DR automatically. This confirms that COM is an official internal
  integration mechanism.
- `C:\TOF-DR\Bin\CustomActionsLog.txt`, lines 35-36, records that registration
  of `TOF_DR.exe` failed while registration of its type library succeeded.
- The interface IIDs and type library are present, but the two application
  coclass CLSIDs and their `LocalServer32` activation entries are absent from
  both the 32-bit and 64-bit registry views.

## Embedded Automation model

`C:\TOF-DR\Bin\TOF_DR.exe`:

- Product version: 3.4.0.7, x64
- SHA-256: `6F5B3948312B85CFE9ED8B09CFB8291F6EB048E485323130959B8E03D5DA74CE`
- Type library: `{55EFC118-F07C-4B88-A499-C64A11BB7AA1}`
- `TOF_DR_ToolServer` CLSID:
  `{8FAFFEE2-6663-4360-8073-1BE40AB62AA5}`
- `WinCadenceApp` CLSID:
  `{31513769-BED2-4BE7-AB4D-6C42D9E64A7C}`

The `ITOF_DR_ToolServer` dual `IDispatch` interface includes data and export
operations such as `LoadPeakFile`, `PlayBackRawFile`, `OpenTofDataFile`,
`SaveSpectraToFile`, `SaveImagesToFile`, `SaveProfilesToFile`,
`Save3dImagesToFile`, event-sink registration, and detector-calibration peak
queries.

The event interface exposes the scientific evidence needed for an auditable
calibration UI:

- `MassCalParamsChanged(slope, intercept)`
- `MassCalPeakAdded(speciesFormula, flightTime, mass)`
- `MassCalPeakStringChanged(calibrationPeaks)`
- `MassCalPeaksCleared`
- corresponding MS2 calibration events

`IWinCadenceApp` exposes spectra, images, depth profiles, peaks, integrals,
mass deviations, centroids, calculated masses, acquisition fields, and raster
information.

## Other inspected surfaces

- Installed `pj*.dll` and graph/image controls expose numerous registered COM
  data objects, but they have no third-party SDK documentation.
- `SysLogQueue.SystemLogQueue.1` writes logs but does not provide a read or
  subscription API. Existing logs do not contain per-run calibration evidence.
- Mass-calibration `.phi` settings are readable configuration, not a record of
  the reference peaks and fitted result from each operation.
- No supported analysis CLI, HTTP service, named-pipe service, DDE endpoint,
  header files, IDL files, SDK samples, or Automation help file was found.

## Product implication

The reference application's backend contract confirms that a professional
calibration workflow must retain the reference species, observed value,
flight-time/mass evidence, coefficients, and changes over time. TOF-SIMS Studio
therefore implements its own documented `OperationRecord` and calibration
evidence model rather than depending on an unregistered, undocumented vendor
COM server.

Re-running `CustomActions.exe` or `TOF_DR.exe /RegServer` could change the
reference installation and system registry. That action requires explicit
authorization and vendor-impact assessment; it was intentionally not used as
part of this read-only investigation.
