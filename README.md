# UNI-T UTG2062X EMC32 Driver

This folder contains EMC32 GenericGenerator configuration files and a small
Python application for the UNI-T UTG2062X waveform generator. All EMC32
configurations control channel 1 (CH1) through SCPI over LAN or USB/VISA.

## EMC32 configurations

| File | Load configured on CH1 | EMC32 level range |
|---|---:|---:|
| `Uni-t_2062x_HiRes_Vpp.DeviceConfiguration` | High resistance (1 Mohm) | 0.002 to 10 Vpp |
| `Uni-t_2062x_50Ohm_Vpp.DeviceConfiguration` | 50 ohm | 0.001 to 5 Vpp |
| `Uni-t_2062x_50Ohm_dBm.DeviceConfiguration` | 50 ohm | -56.02 to +17.96 dBm |

The high-resistance configuration is the default choice. The 50-ohm dBm
configuration is intended for applications that specify generator levels in
dBm.

Each configuration resets the instrument at initialization, waits one second,
turns CH1 output off, and then configures the selected load and amplitude unit.
The output must be enabled separately by EMC32.

## Install and select an EMC32 configuration

1. Copy the required `.DeviceConfiguration` file into the EMC32 generator
   configuration directory:

   ```text
   <EMC32 installation>\Execute\Configuration\Generators
   ```

2. In EMC32, create or edit the Generic Generator device.
3. Select the required command parameter set:

   - `Uni-t_2062x_HiRes_Vpp`
   - `Uni-t_2062x_50Ohm_Vpp`
   - `Uni-t_2062x_50Ohm_dBm`

4. Configure the VISA resource for the instrument. The current LAN resource is:

   ```text
   TCPIP0::192.168.32.219::inst0::INSTR
   ```

5. Connect the EMC setup to CH1 and select the configuration that matches the
   physical load. Use the 50-ohm configurations only with a 50-ohm system.

## Standalone level-unit demonstration

`utg2062x_level_demo.py` connects directly through the Windows VISA runtime
(`visa32.dll`) and demonstrates Vpp, Vrms, and dBm level modes at 22 MHz.
No third-party Python packages are required.

The script reads the VISA resource from `address.txt` by default. Use
`--resource` to override it.

```powershell
python .\utg2062x_level_demo.py --load both
```

Available load selections:

- `--load 50` - 50-ohm test only
- `--load hires` - high-resistance test only
- `--load both` - both tests; this is the default

Press Space to advance after each displayed level mode. The script leaves CH1
output state unchanged. dBm is evaluated with a 50-ohm load because it is a
power reference.

## Notes

- The generator supports 1 uHz to 60 MHz on CH1.
- The Vpp configurations use EMC32 `Unit=V` with `Detector=Peak`, which is the
  GenericGenerator convention for entering peak-to-peak voltage.
- All SCPI messages use line-feed termination.
- The driver deliberately uses no trailing SCPI semicolon because the UTG2062X
  does not respond correctly to messages ending with one.
