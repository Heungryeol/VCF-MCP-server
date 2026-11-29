# =============================================================================
# Photon OS 5 VM for brcm-mcp, built on vCenter (vsphere-iso).
# Adapted from an earlier appliance build: same ISO/kickstart/boot path, which
# is proven on this vCenter; the app layer is a git clone + install.sh instead
# of a docker bundle, so the deployed VM keeps updating with update.sh.
#
#   packer init  deploy/ova/packer
#   packer build -var-file=deploy/ova/packer/brcm-mcp.auto.pkrvars.hcl \
#                -var source_bundle=dist/brcm-mcp-src.bundle deploy/ova/packer
#
# Output: deploy/ova/output/ovf/<vm_name>/ -> build-ova.sh turns it into an OVA.
# =============================================================================
packer {
  required_version = ">= 1.10.0"
  required_plugins {
    vsphere = {
      version = ">= 1.4.0"
      source  = "github.com/hashicorp/vsphere"
    }
  }
}

# ---------- vCenter ----------
variable "vcenter_server"   { type = string }
variable "vcenter_username" { type = string }
variable "vcenter_password" {
  type      = string
  sensitive = true
}
variable "vcenter_insecure" {
  type    = bool
  default = false
}
variable "datacenter" { type = string }
variable "cluster"    { type = string }
variable "datastore"  { type = string }
variable "network"    { type = string }
variable "folder" {
  type    = string
  default = ""
}
variable "resource_pool" {
  type    = string
  default = ""
}

# ---------- Photon OS ISO ----------
variable "iso_path" {
  type    = string
  default = ""
}
variable "iso_url" {
  type    = string
  default = ""
}
variable "iso_checksum" {
  type    = string
  default = "none"
}

# ---------- VM ----------
variable "vm_name" {
  type    = string
  default = "brcm-mcp-photon5-build"
}
variable "cpus" {
  type    = number
  default = 2
}
# Three products and their document indexes share one process; one product
# with documents measured 512 MB RSS.
variable "memory_mb" {
  type    = number
  default = 4096
}
variable "os_disk_gb" {
  type    = number
  default = 40
}
variable "build_password" {
  type      = string
  sensitive = true
}
variable "source_bundle" {
  type        = string
  description = "git bundle of the repository, made by build-ova.sh"
}
variable "git_remote" {
  type        = string
  default     = "https://github.com/Heungryeol/VCF-MCP-server.git"
  description = "where update.sh fetches from after deployment"
}

# ---------- network while building ----------
variable "build_ip" {
  type    = string
  default = ""
}
variable "build_prefix" {
  type    = number
  default = 24
}
variable "build_gateway" {
  type    = string
  default = ""
}
variable "build_dns" {
  type    = list(string)
  default = []
}
variable "build_domain" {
  type    = string
  default = ""
}

locals {
  static_network = {
    version  = "2"
    hostname = "brcm-mcp"
    ethernets = {
      id0 = {
        match     = { name = "eth0" }
        dhcp4     = false
        addresses = ["${var.build_ip}/${var.build_prefix}"]
        gateway   = var.build_gateway
        nameservers = {
          addresses = var.build_dns
          search    = var.build_domain != "" ? [var.build_domain] : []
        }
      }
    }
  }
  network_json = var.build_ip != "" ? jsonencode(local.static_network) : jsonencode({ type = "dhcp" })
}

source "vsphere-iso" "brcm" {
  vcenter_server      = var.vcenter_server
  username            = var.vcenter_username
  password            = var.vcenter_password
  insecure_connection = var.vcenter_insecure
  datacenter          = var.datacenter
  cluster             = var.cluster
  datastore           = var.datastore
  folder              = var.folder
  resource_pool       = var.resource_pool

  vm_name              = var.vm_name
  guest_os_type        = "vmwarePhoton64Guest"
  firmware             = "bios"
  CPUs                 = var.cpus
  RAM                  = var.memory_mb
  disk_controller_type = ["pvscsi"]
  storage {
    disk_size             = var.os_disk_gb * 1024
    disk_thin_provisioned = true
  }
  network_adapters {
    network      = var.network
    network_card = "vmxnet3"
  }
  notes = "BRCM MCP gateway (vCenter, NSX, VCF Operations) on Photon OS 5"

  # The Photon installer only reads a CD on SATA (IDE gives "medium is not readable").
  cdrom_type   = "sata"
  iso_paths    = var.iso_path != "" ? [var.iso_path] : null
  iso_url      = var.iso_url != "" ? var.iso_url : null
  iso_checksum = var.iso_url != "" ? var.iso_checksum : null

  # Kickstart on a second virtual CD (needs xorriso on the build machine).
  cd_label = "BRCMKS"
  cd_content = {
    "photon-ks.json" = templatefile("${abspath(path.root)}/ks/photon-ks.json", {
      build_password = var.build_password
      network_json   = local.network_json
    })
  }

  # isolinux menu -> <esc> -> boot: prompt; sr0 = Photon ISO, sr1 = kickstart CD
  boot_wait = "10s"
  boot_command = [
    "<esc><wait2s>",
    "vmlinuz initrd=initrd.img root=/dev/ram0 loglevel=3 ks=/dev/sr1:/photon-ks.json photon.media=cdrom",
    "<enter>"
  ]

  ip_wait_timeout  = "30m"
  ssh_host         = var.build_ip != "" ? var.build_ip : null
  ssh_username     = "root"
  ssh_password     = var.build_password
  ssh_timeout      = "45m"
  shutdown_command = "shutdown -P now"
  shutdown_timeout = "10m"

  remove_cdrom        = true
  convert_to_template = false

  export {
    output_directory = "${abspath(path.root)}/../output/ovf"
    force            = true
    manifest         = "sha256"
  }
}

build {
  sources = ["source.vsphere-iso.brcm"]

  provisioner "file" {
    source      = var.source_bundle
    destination = "/tmp/brcm-mcp-src.bundle"
  }

  provisioner "shell" {
    script           = "${abspath(path.root)}/scripts/provision.sh"
    environment_vars = ["GIT_REMOTE=${var.git_remote}"]
  }

  provisioner "shell" {
    script            = "${abspath(path.root)}/scripts/cleanup.sh"
    expect_disconnect = true
  }
}
