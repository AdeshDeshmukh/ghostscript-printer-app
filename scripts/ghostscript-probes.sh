#!/bin/bash
# Run inside the unmodified image. These are representative filenames, not
# a complete model list. Keep dependency diagnostics separate from the TSV.
set -eu
dirs=(/usr/bin /usr/sbin /usr/local/bin /usr/{lib,lib64}/{ghostscript-printer-app,cups}/{filter,backend,driver})
printf 'part\tprobe\tstate\tpath\n'
probe() {
    local part=$1 name dir path state found
    shift
    for name in "$@"; do
        found=no
        for dir in "${dirs[@]}"; do
            path=$dir/$name
            [[ -e $path || -L $path ]] || continue
            found=yes
            if [[ ! -e $path ]]; then
                state=unresolved
            elif [[ ! -f $path || ! -x $path ]]; then
                state=not-executable
            else
                state=executable
                if command -v ldd >/dev/null; then
                    printf '\n%s\n' "$path" >&2
                    ldd "$path" >&2 || echo 'Check script interpreter or static linkage' >&2
                fi
            fi
            printf '%s\t%s\t%s\t%s\n' "$part" "$name" "$state" "$path"
        done
        if [[ $found == no ]]; then
            printf '%s\t%s\tunseen\t-\n' "$part" "$name"
        fi
    done
}

command -v ldd >/dev/null || echo 'ldd unavailable. Linkage unchecked.' >&2
probe hplip hpijs
probe c2050 c2050
probe cjet cjet
probe min12xxw min12xxw
probe pnm2ppa pnm2ppa calibrate_ppa
probe c2esp c2esp c2espC
probe dymo-cups-drivers raster2dymolw raster2dymolm
probe foo2zjs foo2zjs foo2zjs-wrapper
probe fxlinuxprint pdftopdffx pdftopjlfx pstopdffx
probe m2300w m2300w m2300w-wrapper m2400w-wrapper
probe printer-driver-oki okijobaccounting rastertookidotmatrix rastertookimonochrome
probe pxljr ijs_pxljr
probe rastertosag-gdi rastertosag-gdi
probe splix pstoqpdl rastertoqpdl
probe brlaser rastertobrlaser
probe ptouch-driver rastertoptch
probe runtime ghostscript-printer-app gs foomatic-rip gstoraster pdftops rastertoescpx rastertopclx rastertoepson rastertohp rastertolabel
probe discovery driverless ippfind
probe backend snmp dnssd usb socket ipp ipps lpd
