# Built by packaging/build-rpm.sh, which passes the version and source dir:
#   rpmbuild -bb --define "plumb_version X.Y.Z" --define "plumb_src DIR" plumb.spec
%global app_id io.github.brent_holden.Plumb

Name:           plumb
Version:        %{plumb_version}
Release:        1%{?dist}
Summary:        Live PipeWire patchbay

License:        GPL-3.0-or-later
URL:            https://github.com/brent-holden/plumb
BuildArch:      noarch

BuildRequires:  desktop-file-utils
BuildRequires:  libappstream-glib
BuildRequires:  python3
BuildRequires:  python3-gobject
BuildRequires:  gtk4
BuildRequires:  libadwaita
# cairo-1.0.typelib, which the Gtk bindings import in %check
BuildRequires:  gobject-introspection

Requires:       python3
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       gobject-introspection
Requires:       pipewire-utils

%description
See which apps are playing to which audio devices, and re-route them by
dragging. Plumb draws the live PipeWire graph, keeps node positions where
you put them, and makes and breaks links with pw-link.

%prep

%build

%install
%{plumb_src}/packaging/stage.sh %{buildroot}

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/%{app_id}.desktop
appstream-util validate-relax --nonet %{buildroot}%{_metainfodir}/%{app_id}.metainfo.xml
cd %{plumb_src} && python3 -I tests/test_core.py

%files
%license %{_datadir}/licenses/plumb/LICENSE
%doc %{_datadir}/doc/plumb/README.md
%{_bindir}/plumb
%{_datadir}/plumb/
%{_datadir}/applications/%{app_id}.desktop
%{_datadir}/metainfo/%{app_id}.metainfo.xml
%{_datadir}/icons/hicolor/scalable/apps/%{app_id}.svg

%changelog
* %{plumb_date} Brent Holden <brent.holden@gmail.com> - %{plumb_version}-1
- Plumb %{plumb_version}; see https://github.com/brent-holden/plumb/releases