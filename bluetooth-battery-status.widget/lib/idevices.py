"""Battery of iPhones / iPads connected over USB, via libimobiledevice.

Usage: idevices.py /path/to/ideviceinfo

Prints one JSON array of {"name", "percent", "charging"} on stdout, and
nothing else: any error leaves the array empty, and nothing is written to
stderr (a single stderr byte makes Ubersicht re-render the widget as an error).

Only devices that are on USB AND already trust this Mac are queried. The trust
check reads the pair record straight from usbmuxd (ReadPairRecord), which never
contacts the device. libimobiledevice's own checks can't be used for this:
`idevicepair validate` and `ideviceinfo` both go through
lockdownd_client_new_with_handshake, which calls lockdownd_pair when no pair
record exists, so an untrusted device would get a "Trust This Computer?"
prompt on every refresh.
"""
import json
import plistlib
import socket
import struct
import subprocess
import sys

USBMUXD = '/var/run/usbmuxd'
TIMEOUT = 4  # seconds per call; Ubersicht gives the whole command ~refreshFrequency


def usbmux(msg):
    """Send one plist request to usbmuxd and return the plist reply."""
    body = plistlib.dumps(dict(msg, ClientVersionString='bluetooth-battery-status',
                               ProgName='bluetooth-battery-status'))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(TIMEOUT)
        s.connect(USBMUXD)
        # header: total length, version 1, message type 8 (plist), tag
        s.sendall(struct.pack('<IIII', 16 + len(body), 1, 8, 1) + body)
        data = b''
        while len(data) < 16:
            chunk = s.recv(16 - len(data))
            if not chunk:
                raise IOError('usbmuxd closed')
            data += chunk
        size = struct.unpack('<IIII', data)[0] - 16
        data = b''
        while len(data) < size:
            chunk = s.recv(size - len(data))
            if not chunk:
                raise IOError('usbmuxd closed')
            data += chunk
    return plistlib.loads(data)


def trusted_usb_udids():
    """UDIDs of devices on USB that have a pair record (i.e. trust this Mac).
    A device with Wi-Fi sync on is listed twice (USB and Network); only the
    USB entry counts, so a phone that's merely nearby never shows up."""
    udids = []
    for dev in usbmux({'MessageType': 'ListDevices'}).get('DeviceList', []):
        props = dev.get('Properties', {})
        udid = props.get('SerialNumber')
        if props.get('ConnectionType') != 'USB' or not udid or udid in udids:
            continue
        if 'PairRecordData' in usbmux({'MessageType': 'ReadPairRecord', 'PairRecordID': udid}):
            udids.append(udid)
    return udids


def ideviceinfo(tool, udid, *args):
    # No -n: ideviceinfo stays on USB (IDEVICE_LOOKUP_USBMUX).
    out = subprocess.run([tool, '-u', udid, '-x'] + list(args), capture_output=True,
                         timeout=TIMEOUT, check=True).stdout
    return plistlib.loads(out)


def main():
    tool = sys.argv[1]
    devices = []
    try:
        udids = trusted_usb_udids()
    except Exception:
        udids = []
    for udid in udids:
        try:
            battery = ideviceinfo(tool, udid, '-q', 'com.apple.mobile.battery')
            percent = battery.get('BatteryCurrentCapacity')
            if not battery.get('HasBattery', True) or not isinstance(percent, int) \
                    or not 0 <= percent <= 100:
                continue
            try:
                name = ideviceinfo(tool, udid, '-k', 'DeviceName')
            except Exception:
                name = None
            devices.append({
                'name': name if isinstance(name, str) and name.strip() else 'iPhone',
                'percent': percent,
                # Measured from the device, so this is real charging, not "on
                # the cable": it reads false when full, or when iOS holds the
                # charge (Optimized Charging) while still plugged in.
                'charging': battery.get('BatteryIsCharging') is True,
            })
        except Exception:
            continue
    print(json.dumps(devices))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('[]')
