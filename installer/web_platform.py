# SPDX-License-Identifier: GPL-2.0-only
"""Read-only OS adapters for the dependency-free local web interface."""
import ctypes
import ipaddress
import os
import socket
import stat
import sys
from pathlib import Path, PurePosixPath


def _unix_ipv4():
    class IfAddrs(ctypes.Structure):
        pass
    pointer = ctypes.POINTER(IfAddrs)
    IfAddrs._fields_ = [('next', pointer), ('name', ctypes.c_char_p), ('flags', ctypes.c_uint),
                       ('addr', ctypes.c_void_p), ('netmask', ctypes.c_void_p),
                       ('other', ctypes.c_void_p), ('data', ctypes.c_void_p)]
    library = ctypes.CDLL(None, use_errno=True)
    library.getifaddrs.argtypes = [ctypes.POINTER(pointer)]
    library.getifaddrs.restype = ctypes.c_int
    library.freeifaddrs.argtypes = [pointer]
    first = pointer()
    if library.getifaddrs(ctypes.byref(first)):
        raise OSError(ctypes.get_errno(), 'IPv4 interface enumeration failed')
    rows = []
    try:
        current = first
        while current:
            entry = current.contents
            if entry.flags & 1 and entry.addr:
                prefix = ctypes.string_at(entry.addr, 2)
                family = prefix[1] if sys.platform == 'darwin' else int.from_bytes(prefix, sys.byteorder)
                if family == socket.AF_INET:
                    address = socket.inet_ntop(socket.AF_INET, ctypes.string_at(entry.addr, 8)[4:8])
                    rows.append({'address': address, 'interface': entry.name.decode('utf-8', 'replace')})
            current = entry.next
    finally:
        library.freeifaddrs(first)
    return rows


def _windows_ipv4():
    class SocketAddress(ctypes.Structure):
        _fields_ = [('address', ctypes.c_void_p), ('length', ctypes.c_int)]
    class Unicast(ctypes.Structure):
        pass
    up = ctypes.POINTER(Unicast)
    Unicast._fields_ = [('length', ctypes.c_uint32), ('flags', ctypes.c_uint32),
                       ('next', up), ('socket', SocketAddress)]
    class Adapter(ctypes.Structure):
        pass
    ap = ctypes.POINTER(Adapter)
    Adapter._fields_ = [('length', ctypes.c_uint32), ('index', ctypes.c_uint32), ('next', ap),
                        ('name', ctypes.c_char_p), ('unicast', up), ('anycast', ctypes.c_void_p),
                        ('multicast', ctypes.c_void_p), ('dns', ctypes.c_void_p),
                        ('suffix', ctypes.c_wchar_p), ('description', ctypes.c_wchar_p),
                        ('friendly', ctypes.c_wchar_p), ('physical', ctypes.c_ubyte * 8),
                        ('physical_length', ctypes.c_uint32), ('flags', ctypes.c_uint32),
                        ('mtu', ctypes.c_uint32), ('type', ctypes.c_uint32), ('status', ctypes.c_uint32)]
    get = ctypes.WinDLL('iphlpapi').GetAdaptersAddresses
    get.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ap, ctypes.POINTER(ctypes.c_uint32)]
    get.restype = ctypes.c_uint32
    size = ctypes.c_uint32(15000)
    for _ in range(3):
        if size.value > 16 * 1024 * 1024:
            raise OSError('IPv4 adapter response too large')
        buffer = ctypes.create_string_buffer(size.value)
        first = ctypes.cast(buffer, ap)
        status = get(socket.AF_INET, 2 | 4 | 8 | 0x100, None, first, ctypes.byref(size))
        if status == 111:
            continue
        if status:
            raise OSError('IPv4 adapter enumeration failed')
        rows = []
        current = first
        while current:
            adapter = current.contents
            # A direct Ethernet link can be down while waiting for power.
            if adapter.status == 1 or adapter.type == 6:
                address = adapter.unicast
                while address:
                    entry = address.contents
                    if entry.socket.address and entry.socket.length >= 8:
                        raw = ctypes.string_at(entry.socket.address, 8)
                        if int.from_bytes(raw[:2], 'little') == socket.AF_INET:
                            rows.append({'address': socket.inet_ntop(socket.AF_INET, raw[4:8]),
                                         'interface': adapter.friendly or 'Ethernet', 'link_up': adapter.status == 1})
                    address = entry.next
            current = adapter.next
        return rows
    raise OSError('IPv4 adapter enumeration changed repeatedly')


def _darwin_manual_ipv4():
    """Include manually configured macOS Ethernet IPv4 addresses even while link is inactive."""
    import plistlib
    rows = []
    try:
        with open('/Library/Preferences/SystemConfiguration/preferences.plist', 'rb') as fp:
            prefs = plistlib.load(fp)
    except Exception:
        return rows
    for svc in prefs.get('NetworkServices', {}).values():
        if not isinstance(svc, dict):
            continue
        ipv4 = svc.get('IPv4') or {}
        iface = (svc.get('Interface') or {}).get('DeviceName')
        if ipv4.get('ConfigMethod') == 'Manual' and iface:
            for addr in ipv4.get('Addresses') or []:
                rows.append({'address': str(addr), 'interface': str(iface)})
    return rows


def detect_ipv4():
    """Return IPv4 candidates without commands or outbound packets."""
    try:
        rows = _windows_ipv4() if os.name == 'nt' else _unix_ipv4()
        if sys.platform == 'darwin':
            rows = rows + _darwin_manual_ipv4()
    except (OSError, AttributeError) as error:
        raise OSError('Choose the PC Ethernet IPv4 address manually') from error
    result = {}
    for row in rows:
        address = ipaddress.IPv4Address(row['address'])
        if not address.is_unspecified and not address.is_multicast:
            result[(str(address), row['interface'])] = dict(row, loopback=address.is_loopback)
    return sorted(result.values(), key=lambda row: (row['loopback'], row['interface'], row['address']))


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


class Folders:
    """Directory names only, rooted navigation, no symlink/reparse traversal."""
    def __init__(self, roots=None):
        if roots is None:
            roots = [('home', 'Home', Path.home())]
            if os.name == 'nt':
                drives = ctypes.windll.kernel32.GetLogicalDrives()
                roots += [('drive-' + chr(65 + n), chr(65 + n) + ':', Path(chr(65 + n) + ':\\'))
                          for n in range(26) if drives & (1 << n)]
            else:
                roots.append(('files', 'Files', Path('/Volumes') if sys.platform == 'darwin' else Path('/')))
        self.roots = {}
        for key, label, path in roots:
            try:
                resolved = Path(path).resolve(strict=True)
                if resolved.is_dir():
                    self.roots[key] = (label, resolved)
            except OSError:
                continue  # A removable drive can exist without inserted media.


    def catalogue(self):
        return [{'id': key, 'label': label} for key, (label, _) in self.roots.items()]

    def list(self, root, relative=''):
        if root not in self.roots or not isinstance(relative, str) or len(relative) > 4096 or \
                '\\' in relative or ':' in relative or '\0' in relative or relative.startswith('/'):
            raise ValueError('Choose a folder inside an available location')
        pieces = PurePosixPath(relative).parts
        if any(p in ('.', '..') for p in pieces):
            raise ValueError('Parent traversal is not allowed')
        base = self.roots[root][1]
        path = base
        descriptors = []
        try:
            # On POSIX, hold and enumerate the actual directory, not a racy path.
            if os.name != 'nt':
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                descriptors.append(os.open(base, flags))
            for piece in pieces:
                path /= piece
                if os.name != 'nt':
                    descriptors.append(os.open(piece, flags, dir_fd=descriptors[-1]))
                if is_link(path.lstat()) or not path.is_dir():
                    raise ValueError('Linked folders cannot be browsed; select their original location')
            resolved = path.resolve(strict=True)
            resolved.relative_to(base)
            before = path.stat()
            children = []
            with os.scandir(descriptors[-1] if descriptors else path) as entries:
                for entry in entries:
                    if len(children) >= 2000:
                        raise ValueError('Too many folders; enter a more specific path')
                    if entry.is_dir(follow_symlinks=False) and not is_link(entry.stat(follow_symlinks=False)):
                        children.append({'name': entry.name, 'relative': '/'.join((*pieces, entry.name))})
            if is_link(path.lstat()) or not os.path.samestat(before, path.stat()) or path.resolve(strict=True) != resolved:
                raise ValueError('Folder changed while browsing; try again')
            return {'root': root, 'relative': '/'.join(pieces), 'path': display_path(resolved),
                    'parent': '/'.join(pieces[:-1]) if pieces else None,
                    'directories': sorted(children, key=lambda row: row['name'].casefold())}
        finally:
            for fd in reversed(descriptors):
                os.close(fd)


def display_path(path):
    path = Path(path)
    try:
        relative = path.relative_to(Path.home())
        return '~' + ('/' + relative.as_posix() if relative.parts else '')
    except ValueError:
        return str(path)
